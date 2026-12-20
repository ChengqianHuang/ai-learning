"""两种模型来源：MiniMax 真实调用，或本地回放同一套工具调用格式。

回放不是 mock 数据：它读上一轮真实的工具结果决定下一步，所以链路验证的是
「模型—工具—证据」的接线，而不是预设答案。
"""
import json
import os
from urllib.error import HTTPError, URLError
from urllib.request import Request, urlopen

from core.tools import TOOLS

SYSTEM = (
    "你是企业风险识别 agent。调查一家公司时按需调用工具："
    "resolve_entity 定位实体；entity_profile 读基本面；ownership_chain 看股权穿透；"
    "related_events 看风险传导；list_risk_signals 读规则产出的信号；"
    "search_disclosure 在年报正文里检索原文，doc_id 用「股票代码_2025」，"
    "如 601668_2025，不确定时不传就全库检索。"
    "investigation_gaps 列出记录缺哪些字段；find_by_reference 按文号查；"
    "read_excerpt 读原文某行；submit_fact 提交候选事实到待核队列。"
    "web_search 联网搜公开网页（360 搜索），只在图谱和年报都查不到的主体或线索时用；"
    "网页摘要只当待核线索，不能单凭摘要认定处罚、金额或日期，引用时写明是网页来源并放进未验证事项。"
    "mark_risk 和 request_review 是写操作，受角色限制。"
    "只能依据工具返回的事实作答，不得编造实体、金额或日期。"
    "每条结论后标注证据编号，写成 [E1]。"
    "结论段第一行固定写机器可读的判断，三选一，逐字照抄格式："
    "「风险判断：有风险」或「风险判断：无风险」或「风险判断：材料不足」。"
    "这一行不加修饰、不加逗号、不写「但不能排除」；第二行起再给依据。"
    "判断标准按下面三条执行，不要自由裁量："
    "一，「名下」指本体及其分支机构与控股子公司。名下可查到的处罚决定 ≥ 2 份且决定日齐全，判有风险；"
    "二，名下处罚决定 ≤ 1 份且该记录文号、金额、日期齐全，判无风险；"
    "三，investigation_gaps 显示关键字段（文号、决定日、金额）缺失，且按文号查、"
    "读原文都补不到，才判材料不足。"
    "材料不足是最后的退路，不是默认答案：只要份数或字段够判，就必须判。"
    "输出四段：结论 / 风险信号 / 证据 / 未验证事项。"
)


DEFAULT_MODEL = "MiniMax-M3.1-Flash"
MINIMAX_BASE = "https://api.minimax.cn"


def _api_key():
    api_key = os.environ.get("MINIMAX_API_KEY", "").strip()
    if not api_key:
        raise ValueError("真实模型模式需要环境变量 MINIMAX_API_KEY")
    return api_key


def list_minimax_models(timeout=20):
    """读 MiniMax 的模型列表接口（Anthropic 兼容端点）。

    返回 [{"id": ..., "display_name": ..., "created_at": ...}]，按接口返回顺序。
    平台新增或下线模型时页面自动跟上，不用改代码。
    """
    request = Request(
        f"{MINIMAX_BASE}/anthropic/v1/models",
        headers={"x-api-key": _api_key(), "anthropic-version": "2023-06-01"},
    )
    try:
        with urlopen(request, timeout=timeout) as response:
            body = json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"MiniMax 模型列表返回 HTTP {error.code}") from None
    except (URLError, TimeoutError):
        raise RuntimeError("MiniMax 模型列表接口连接失败或超时") from None
    return [
        {
            "id": str(item.get("id") or ""),
            "display_name": str(item.get("display_name") or item.get("id") or ""),
            "created_at": str(item.get("created_at") or ""),
        }
        for item in (body.get("data") or [])
        if item.get("id")
    ]


def minimax_reply(messages, model=None):
    api_key = _api_key()
    payload = {
        "model": (model or os.getenv("MINIMAX_MODEL", DEFAULT_MODEL)).strip(),
        "max_tokens": 4096,
        "output_config": {"effort": "low"},
        "system": SYSTEM,
        "tools": TOOLS,
        "messages": messages,
    }
    request = Request(
        f"{MINIMAX_BASE}/anthropic/v1/messages",
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers={"Content-Type": "application/json", "anthropic-version": "2023-06-01"},
    )
    request.add_unredirected_header("x-api-key", api_key)
    try:
        with urlopen(request, timeout=90) as response:
            return json.load(response)
    except HTTPError as error:
        raise RuntimeError(f"MiniMax 返回 HTTP {error.code}") from None
    except (URLError, TimeoutError):
        raise RuntimeError("MiniMax 连接失败或超时") from None


def replay_reply(messages, evidence):
    results = _tool_results(messages)
    step = len(results)

    if step == 0:
        return _tool_use(1, "resolve_entity", {"keyword": "示例科技"})
    if step == 1:
        entity = _entity_id(results[0])
        return _tool_use(2, "entity_profile", {"entity_id": entity})
    if step == 2:
        entity = _entity_id(results[0])
        return _tool_use(3, "ownership_chain", {"entity_id": entity, "max_depth": 3})
    if step == 3:
        entity = _entity_id(results[0])
        return _tool_use(4, "related_events", {"entity_id": entity, "depth": 2})
    if step == 4:
        return _tool_use(5, "list_actions", {"role": "analyst"})
    if step == 5:
        entity = _entity_id(results[0])
        return _tool_use(
            6,
            "execute_action",
            {
                "action": "标记风险",
                "target": entity,
                "reason": "关联方被执行，报告需标注",
                "role": "analyst",
            },
        )
    if step == 6:
        entity = _entity_id(results[0])
        return _tool_use(
            7,
            "execute_action",
            {
                "action": "发起核查",
                "target": entity,
                "reason": "核实被执行案件对目标公司的影响",
                "role": "reviewer",
            },
        )
    return _end_turn(_compose_report(results, evidence))


def _tool_results(messages):
    found = []
    for message in messages:
        content = message.get("content")
        if isinstance(content, list):
            found.extend(block for block in content if block.get("type") == "tool_result")
    return found


def _entity_id(block):
    payload = json.loads(block["content"])
    data = payload["data"]
    if isinstance(data, dict) and "candidates" in data:
        return data["candidates"][0]["id"]
    if isinstance(data, list):
        return data[0]["id"]
    return data["id"]


def _tool_use(index, name, arguments):
    return {
        "stop_reason": "tool_use",
        "content": [
            {
                "type": "tool_use",
                "id": f"replay-{index}",
                "name": name,
                "input": arguments,
            }
        ],
    }


def _end_turn(text):
    return {"stop_reason": "end_turn", "content": [{"type": "text", "text": text}]}


def _refs(value, collected):
    if isinstance(value, dict):
        for ref in value.get("evidence_refs", []):
            collected.append(ref)
        for item in value.values():
            _refs(item, collected)
    elif isinstance(value, list):
        for item in value:
            _refs(item, collected)
    return collected


def _is_related(event):
    scopes = event.get("scopes") or []
    return bool(scopes) and scopes[0].get("relation") not in (None, "自身")


def _compose_report(results, evidence):
    profile = json.loads(results[1]["content"])["data"]
    chains = json.loads(results[2]["content"])["data"]
    events = json.loads(results[3]["content"])["data"]

    refs = _refs(events, [])
    facts = []
    for event in events:
        ref = event["evidence_refs"][0] if event.get("evidence_refs") else None
        amount = f"{event['amount'] / 10000:.0f} 万" if event["amount"] else "金额未披露"
        # events_of 返回的是 kind / reasons / event_date / scopes，不是旧的 type / reason / date / distance
        reasons = event.get("reasons") or ["事由未载"]
        scopes = event.get("scopes") or [{"relation": "自身"}]
        place = f"经{scopes[0]['relation']}" if scopes[0].get("relation") != "自身" else "本体"
        moment = event.get("event_date") or "日期未确证"
        state = event.get("state") or "状态未知"
        facts.append(
            f"- {event['kind']}：{reasons[0]}，{amount}，{moment}，{state}（{place}）[{ref}]"
        )

    holder_lines = []
    for path in chains:
        label = " → ".join(f"{step['name']} {step['ratio']:.0%}" for step in path)
        holder_lines.append(f"- {label}")

    passed = "\n".join(facts) if facts else "- 无"
    structure = "\n".join(holder_lines) if holder_lines else "- 无"
    unverified = [
        "- 关联方事件与目标公司之间是否存在资金往来，图上没有对应关系",
        f"- 目标公司对外担保 {profile['guarantees'][0]['amount'] / 10000:.0f} 万是否已触发代偿，缺少代偿记录"
        if profile["guarantees"]
        else "- 无对外担保记录",
    ]

    action_lines = []
    if len(results) > 6:
        mark = json.loads(results[5]["content"])
        escalate = json.loads(results[6]["content"])
        if mark.get("ok"):
            action_lines.append(f"- 标记风险：已批准，凭据 {mark['data']['ticket'].rsplit('#', 1)[-1]}")
        if not escalate.get("ok"):
            action_lines.append(
                f"- 发起核查：被拒（{escalate.get('error', '原因未知')}），需 reviewer 角色确认后重试"
            )
    action_text = "\n".join(action_lines) if action_lines else "- 无"

    return (
        f"结论\n{profile['name']}（{profile['code']}）共有 {len(events)} 项风险信号，"
        f"其中 {sum(1 for e in events if _is_related(e))} 项来自关联方，"
        f"{sum(1 for e in events if not _is_related(e))} 项来自公司自身。\n\n"
        f"风险信号\n{passed}\n\n"
        f"证据\n共引用 {len(set(refs))} 条证据，逐条对应到文档与位置，编号见行尾。\n\n"
        f"股权结构\n{structure}\n\n"
        f"动作\n{action_text}\n\n"
        f"未验证事项\n" + "\n".join(unverified)
    )
