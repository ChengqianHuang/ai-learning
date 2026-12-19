"""风险识别 agent：模型决定调哪个工具，工具从图谱取事实，报告必须带可回溯证据。"""
import json
import os
import re
import time
from concurrent.futures import ThreadPoolExecutor
from datetime import date

from core.tools import TransientError, call_tool
from core.trace import Step

RETRY_LIMIT = 2
BACKOFF = 0.5
TOKEN_BUDGET = int(os.getenv("AGENT_TOKEN_BUDGET", "80000"))


def attach_refs(value, store):
    """把工具结果里的 evidence 抽出来编号，原位置换成 evidence_refs。

    模型只看到编号，看不到文档内容；编号到文档的映射由 agent 保存，
    这样模型无法伪造出处。
    """
    if isinstance(value, dict):
        refs = []
        for item in value.get("evidence", []):
            ref = f"E{len(store) + 1}"
            store[ref] = item
            refs.append(ref)

        # 检索片段自带页码，本身就是一个证据源，直接编号。
        # 不编号的话模型只能自己编，引用校验一跑就整份报告作废。
        if "page" in value and "text" in value and "evidence" not in value:
            ref = f"E{len(store) + 1}"
            store[ref] = {
                "title": f"{value.get('doc_id', '文档')}.pdf",
                "position": f"第 {value['page']} 页",
                "date": date.today().isoformat(),
                "text": str(value.get("text", ""))[:120],
            }
            refs.append(ref)

        cleaned = {k: attach_refs(v, store) for k, v in value.items() if k != "evidence"}
        if refs:
            cleaned["evidence_refs"] = refs
        return cleaned
    if isinstance(value, list):
        return [attach_refs(item, store) for item in value]
    return value


def _call_with_retry(runtime, name, arguments):
    """只有瞬时故障重试。参数错重试一百次也一样错，所以不在这里兜。"""
    last = None
    for attempt in range(RETRY_LIMIT + 1):
        try:
            return call_tool(runtime, name, arguments)
        except TransientError as error:
            last = error
            if attempt < RETRY_LIMIT:
                time.sleep(BACKOFF * (2**attempt))
    return {"ok": False, "error": str(last)}


def _summary(outcome, name):
    if not outcome.get("ok"):
        return str(outcome.get("error") or "")[:90]
    data = outcome.get("data")
    if isinstance(data, list):
        return f"{name} 返回 {len(data)} 条"
    if isinstance(data, dict):
        return f"{name} 返回 {len(data)} 个字段"
    return str(data)[:90]


def _run_one(runtime, call, trace=None, turn=0, store=None, task_id=None):
    name = call.get("name")
    arguments = call.get("input") or {}
    # 已提交过的只读调用直接用缓存，重放不会跑第二遍，也不会产生第二个业务结果。
    if store is not None and task_id:
        cached = store.committed(task_id, name, arguments)
        if cached is not None:
            print(f"  {name} 命中检查点，未重复调用")
            if trace is not None:
                trace.record(
                    Step(turn=turn, tool=name, arguments=arguments, ok=bool(cached.get("ok")),
                         ms=0, summary=f"{name} 命中检查点，未重复调用")
                )
            return cached
    if trace is None:
        outcome = _call_with_retry(runtime, name, arguments)
    else:
        with trace.timed(turn, name, arguments) as step:
            outcome = _call_with_retry(runtime, name, arguments)
            step.ok = bool(outcome.get("ok"))
            step.summary = _summary(outcome, name)
            if not step.ok:
                step.error = str(outcome.get("error") or "")[:200]
    # 只缓存成功结果。失败可能是暂时的，缓存下来会让重试永远拿到旧错误。
    if store is not None and task_id and outcome.get("ok"):
        store.checkpoint(task_id, name, arguments, outcome)
    return outcome


def _format(call, outcome, evidence):
    if outcome["ok"]:
        payload = attach_refs({"ok": True, "data": outcome["data"]}, evidence)
        content = json.dumps(payload, ensure_ascii=False)
        is_error = False
    else:
        payload = {"error": outcome["error"]}
        if outcome.get("hint"):
            payload["hint"] = outcome["hint"]
        content = json.dumps(payload, ensure_ascii=False)
        is_error = True
    print(f"  {call['id']} {call.get('name')} {'失败' if is_error else '成功'}")
    return {
        "type": "tool_result",
        "tool_use_id": call["id"],
        "content": content,
        "is_error": is_error,
    }


def execute_many(calls, runtime, evidence, trace=None, turn=0, store=None, task_id=None):
    """工具并行跑，编号串行做。

    工具只读图谱，并发安全；evidence store 是普通 dict，并行写会互相覆盖，
    所以拆成两段。
    """
    workers = min(4, len(calls)) or 1
    with ThreadPoolExecutor(max_workers=workers) as pool:
        outcomes = list(
            pool.map(lambda call: _run_one(runtime, call, trace, turn, store, task_id), calls)
        )
    return [_format(call, outcome, evidence) for call, outcome in zip(calls, outcomes)]


def _missing_refs(answer, evidence):
    refs = list(dict.fromkeys(re.findall(r"\[(E\d+)\]", answer)))
    return [ref for ref in refs if ref not in evidence]


def _merge_history(question, history):
    """多轮上下文只带最近两轮的问与答摘要，不重放整个对话。

    证据编号每轮重新分配，历史答案里的编号对当前轮没有意义，所以提示里
    明说不要复用。
    """
    if not history:
        return question
    lines = ["此前对话（仅供参考，不要引用其中的证据编号）："]
    for item in history[-2:]:
        lines.append(f"问：{str(item.get('question', ''))[:200]}")
        lines.append(f"答：{str(item.get('answer', ''))[:260]}")
    lines.append(f"当前问题：{question}")
    return "\n".join(lines)


def _emit(on_event, event):
    if on_event is None:
        return
    try:
        on_event(event)
    except Exception:
        # 推送失败不该打断调查
        pass


def run(
    question,
    reply,
    runtime,
    evidence,
    max_turns,
    trace=None,
    store=None,
    task_id=None,
    on_event=None,
    history=None,
):
    if trace is None:
        from core.trace import Trace

        trace = Trace(question=question)
    trace.turns = 0
    trace.tokens = 0
    messages = [{"role": "user", "content": _merge_history(question, history)}]
    call_ids = set()
    healed = False
    tool_healed = False
    used = 0
    for turn in range(1, max_turns + 1):
        response = reply(messages)
        usage = response.get("usage") or {}
        used += int(usage.get("input_tokens", 0)) + int(usage.get("output_tokens", 0))
        blocks = response.get("content")
        reason = response.get("stop_reason")
        trace.turns = turn
        trace.tokens = used
        print(f"第 {turn} 轮  stop_reason={reason}  tokens={used}/{TOKEN_BUDGET}")
        _emit(on_event, {"type": "turn", "n": turn, "tokens": used})
        if used > TOKEN_BUDGET:
            raise RuntimeError(f"token 预算 {TOKEN_BUDGET} 已耗尽（用了 {used}），中止")
        if not isinstance(blocks, list):
            raise ValueError("模型响应缺少 content")
        calls = [block for block in blocks if block.get("type") == "tool_use"]
        if reason == "end_turn" and not calls:
            text = next((b["text"] for b in blocks if b.get("type") == "text"), "")
            if not text.strip():
                raise RuntimeError("模型结束了任务但没有给出报告")
            missing = _missing_refs(text, evidence)
            if missing and not healed:
                # 只修一次：信息不对称可以补，能力不足补不了。
                healed = True
                print(f"  引用了不存在的编号 {missing}，要求重写")
                messages.append({"role": "assistant", "content": blocks})
                messages.append(
                    {
                        "role": "user",
                        "content": (
                            f"报告引用了不存在的编号：{', '.join(missing)}。"
                            f"当前只能引用这些编号：{', '.join(sorted(evidence))}。"
                            "不要编号码，只引用工具结果里确实出现过的编号，重写完整报告。"
                        ),
                    }
                )
                continue
            trace.finished = True
            _emit(on_event, {"type": "answer", "text": text})
            return text
        if reason != "tool_use" or not calls:
            raise RuntimeError(f"响应异常，stop_reason={reason}")
        messages.append({"role": "assistant", "content": blocks})
        for call in calls:
            call_id = call.get("id")
            if not isinstance(call_id, str) or not call_id or call_id in call_ids:
                raise RuntimeError("工具调用 ID 为空或重复")
            call_ids.add(call_id)
        results = execute_many(calls, runtime, evidence, trace, turn, store, task_id)
        failed = [call.get("name") for call, result in zip(calls, results) if result["is_error"]]
        content = results
        if failed and not tool_healed:
            # 工具失败后的自愈和引用自愈是两件事，各自只修一次。
            tool_healed = True
            names = "、".join(dict.fromkeys(failed))
            print(f"  {len(failed)} 个工具失败（{names}），提示模型修正")
            content = results + [
                {
                    "type": "text",
                    "text": (
                        f"本轮有 {len(failed)} 个工具失败：{names}。"
                        "每个失败返回里都有 hint 字段，按它修正参数后重试；"
                        "不要原样重复同样的调用，也不要换个名字去猜。"
                    ),
                }
            ]
        messages.append({"role": "user", "content": content})
        _emit(
            on_event,
            {
                "type": "tools",
                "n": turn,
                "items": [
                    {
                        "tool": call.get("name"),
                        "ok": not result["is_error"],
                    }
                    for call, result in zip(calls, results)
                ],
            },
        )
    raise RuntimeError(f"达到轮数上限 {max_turns}，仍未生成报告")


def render(answer, evidence):
    refs = list(dict.fromkeys(re.findall(r"\[(E\d+)\]", answer)))
    if not refs:
        raise RuntimeError("报告没有引用任何证据")
    missing = [ref for ref in refs if ref not in evidence]
    if missing:
        raise RuntimeError(f"引用了不存在的证据编号：{missing}")
    lines = [
        f"[{ref}] {evidence[ref]['title']} · {evidence[ref]['position']} · 取得 {evidence[ref]['date']}"
        for ref in refs
    ]
    return answer + "\n\n证据清单\n" + "\n".join(lines)
