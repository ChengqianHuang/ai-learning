"""工具注册表：schema 给模型看，分派函数只认注册过的工具和合法参数。"""
from __future__ import annotations

import json
from contextlib import nullcontext
from pathlib import Path

from rdflib import RDF, Literal, URIRef

from core.graph_rdf import RISK
from rules.engine import collect

BASE = Path(__file__).resolve().parents[1]

TOOLS = [
    {
        "name": "resolve_entity",
        "description": "按公司名称、简称、曾用名或统一社会信用代码定位实体。信用代码优先，其次别名，最后名称相似度。置信度低于 0.85 会进人工复核队列。",
        "input_schema": {
            "type": "object",
            "properties": {
                "keyword": {"type": "string", "minLength": 2, "maxLength": 60}
            },
            "required": ["keyword"],
            "additionalProperties": False,
        },
    },
    {
        "name": "entity_profile",
        "description": "读取单个实体的基本信息、直接股东、对外投资、任职和担保。每条结果都带证据出处。",
        "input_schema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string", "minLength": 4, "maxLength": 200}
            },
            "required": ["entity_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "ownership_chain",
        "description": "向上追溯持股链，返回多层路径。用于找实际控制人和隐性关联，每条边带持股比例和证据。",
        "input_schema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string", "minLength": 4, "maxLength": 200},
                "max_depth": {"type": "integer", "minimum": 1, "maximum": 5, "default": 3},
            },
            "required": ["entity_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "related_events",
        "description": "沿股权、担保、任职关系做 BFS，收集指定半径内所有主体的诉讼、处罚、被执行等事件，带距离和证据。",
        "input_schema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string", "minLength": 4, "maxLength": 200},
                "depth": {"type": "integer", "minimum": 1, "maximum": 3, "default": 2},
            },
            "required": ["entity_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "search_disclosure",
        "description": "在年报正文里做语义检索，返回片段、页码和所属章节。结构化字段看不到的细节（担保明细、关联交易定价、诉讼进展）用它补。",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 60},
                "doc_id": {"type": "string", "minLength": 2, "maxLength": 40},
                "top_k": {"type": "integer", "minimum": 1, "maximum": 8, "default": 4},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fetch_annual_report",
        "description": "从巨潮资讯下载公司最新年报 PDF，切块后并入检索库。之后用 search_disclosure 查原文。需要联网，首次约一分钟（含重建索引）。",
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "minLength": 6, "maxLength": 6},
                "year": {"type": "string", "minLength": 4, "maxLength": 4},
            },
            "required": ["code"],
            "additionalProperties": False,
        },
    },
    {
        "name": "find_by_reference",
        "description": "按公开文号查记录。图谱按 :公开文号 精确匹配，语料按文号全文检索，两边结果分开返回。用于核对某一决定是否已收录、有没有转载。",
        "input_schema": {
            "type": "object",
            "properties": {
                "reference": {"type": "string", "minLength": 2, "maxLength": 60},
                "limit": {"type": "integer", "minimum": 1, "maximum": 20},
            },
            "required": ["reference"],
            "additionalProperties": False,
        },
    },
    {
        "name": "read_excerpt",
        "description": "读某份原文的指定行附近。金额、日期、文号这类字段必须看原文，不能只信检索片段。",
        "input_schema": {
            "type": "object",
            "properties": {
                "doc": {"type": "string", "minLength": 3, "maxLength": 300},
                "line": {"type": "integer", "minimum": 1, "maximum": 100000},
                "span": {"type": "integer", "minimum": 1, "maximum": 10},
            },
            "required": ["doc", "line"],
            "additionalProperties": False,
        },
    },
    {
        "name": "investigation_gaps",
        "description": "列出主体名下处罚记录缺哪些字段（决定日、文号、金额、受罚方），以及待核归属。拿到缺口再决定查什么，不要凭印象猜。",
        "input_schema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string", "minLength": 4, "maxLength": 200},
                "start": {"type": "string", "minLength": 10, "maxLength": 10},
                "end": {"type": "string", "minLength": 10, "maxLength": 10},
            },
            "required": ["entity_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "submit_fact",
        "description": "提交一条候选事实到待核队列。不直接进主图，需复核后才采纳。适合把从原文读到的金额、日期补进来，或登记只有文号没有其他字段的记录。",
        "input_schema": {
            "type": "object",
            "properties": {
                "reference": {"type": "string", "minLength": 2, "maxLength": 60},
                "subject": {"type": "string", "minLength": 2, "maxLength": 120},
                "amount": {"type": ["number", "null"], "minimum": 0},
                "decided_on": {"type": ["string", "null"], "minLength": 10, "maxLength": 10},
                "evidence_doc": {"type": "string", "minLength": 3, "maxLength": 300},
                "evidence_line": {"type": "integer", "minimum": 1, "maximum": 100000},
                "reason": {"type": "string", "minLength": 2, "maxLength": 200},
            },
            "required": ["reference", "subject", "evidence_doc", "evidence_line", "reason"],
            "additionalProperties": False,
        },
    },
    {
        "name": "fetch_company_metrics",
        "description": "从公开数据源抓取公司最新财务指标（营收、成本、净利润、现金流、资产负债），写入图谱后返回。entity_id 必须先由 resolve_entity 得到——股票代码会同时匹配到多个证券节点，猜不得。",
        "input_schema": {
            "type": "object",
            "properties": {
                "code": {"type": "string", "minLength": 6, "maxLength": 6},
                "entity_id": {"type": "string", "minLength": 4, "maxLength": 200},
            },
            "required": ["code", "entity_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "check_action_status",
        "description": "查询动作票据的审批结果。execute_action 返回 pending 之后，用它确认是否已批准或拒绝。",
        "input_schema": {
            "type": "object",
            "properties": {
                "ticket": {"type": "string", "minLength": 4, "maxLength": 200}
            },
            "required": ["ticket"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_risk_signals",
        "description": "列出规则产出的风险信号，含类型、等级、描述和产生规则。信号来自凭证一致性、关联方检测等规则，不是模型推断。",
        "input_schema": {
            "type": "object",
            "properties": {
                "entity_id": {"type": "string", "minLength": 4, "maxLength": 200}
            },
            "required": ["entity_id"],
            "additionalProperties": False,
        },
    },
    {
        "name": "list_actions",
        "description": "列出当前角色可执行的动作，含风险等级、是否需要人工确认。提议动作前先查这个。",
        "input_schema": {
            "type": "object",
            "properties": {
                "role": {"type": "string", "enum": ["analyst", "reviewer", "admin"]}
            },
            "required": ["role"],
            "additionalProperties": False,
        },
    },
    {
        "name": "execute_action",
        "description": "执行受控动作。角色不足会被拒，高风险动作未确认会被拒，所有调用都写审计。agent 不应自行把 confirmed 设为 true。",
        "input_schema": {
            "type": "object",
            "properties": {
                "action": {
                    "type": "string",
                    "enum": ["标记风险", "请求复核", "发起核查", "通知责任人"],
                },
                "target": {"type": "string", "minLength": 4, "maxLength": 200},
                "reason": {"type": "string", "minLength": 2, "maxLength": 200},
                "role": {"type": "string", "enum": ["analyst", "reviewer", "admin"]},
                "confirmed": {"type": "boolean", "default": False},
            },
            "required": ["action", "target", "reason", "role"],
            "additionalProperties": False,
        },
    },
    {
        "name": "web_search",
        "description": "联网搜索公开网页（360 搜索，Playwright 驱动本机 Chrome）。图谱和年报里查不到的主体或线索用它，例如未上市企业、监管处罚公示、新闻。返回标题、链接、摘要，每条带证据编号。网页摘要只是待核线索，不能单凭摘要认定处罚事实；结论仍需原文或图谱依据，否则判材料不足并列未验证事项。约 2-4 秒一次。",
        "input_schema": {
            "type": "object",
            "properties": {
                "query": {"type": "string", "minLength": 2, "maxLength": 80},
                "count": {"type": "integer", "minimum": 1, "maximum": 10, "default": 6},
            },
            "required": ["query"],
            "additionalProperties": False,
        },
    },
]


def _check(schema, arguments):
    properties = schema["properties"]
    for key in schema["required"]:
        if key not in arguments:
            raise ValueError(f"缺少参数 {key}")
    for key, value in arguments.items():
        if key not in properties:
            raise ValueError(f"不支持的参数 {key}")
        spec = properties[key]
        expected = spec.get("type")
        if expected == "string" and not isinstance(value, str):
            raise ValueError(f"{key} 必须是字符串")
        if expected == "integer" and type(value) is not int:
            raise ValueError(f"{key} 必须是整数")
        if expected == "boolean" and not isinstance(value, bool):
            raise ValueError(f"{key} 必须是布尔值")
        if "enum" in spec and value not in spec["enum"]:
            raise ValueError(f"{key} 只能是 {spec['enum']}")
        if expected == "string":
            if len(value) < spec.get("minLength", 0) or len(value) > spec.get("maxLength", 10**9):
                raise ValueError(f"{key} 长度超出范围")
        if expected == "integer":
            if value < spec.get("minimum", -10**9) or value > spec.get("maximum", 10**9):
                raise ValueError(f"{key} 超出范围")


def _record_evidence(graph, records):
    """信号的依据是记录节点，要翻到记录挂的来源文档才有页码可引。"""
    found = []
    for record in records:
        rows = graph.query(
            """
            SELECT ?title ?position ?date WHERE {
                ?record :来源 ?ev .
                ?ev :文档标题 ?title ; :文档位置 ?position ; :取得日期 ?date .
            }
            """,
            initBindings={"record": URIRef(record)},
        )
        for title, position, moment in rows:
            found.append({"title": str(title), "position": str(position), "date": str(moment)})
    return found


class TransientError(RuntimeError):
    """可以重试的失败：网络、超时、资源忙。参数错误和实体不存在不在此列。"""


# 查图谱的工具要串行：rdflib 的 SPARQL 解析器不线程安全。
# search_disclosure 走向量检索，不碰图谱，允许并行。
GRAPH_TOOLS = {
    "resolve_entity",
    "entity_profile",
    "ownership_chain",
    "related_events",
    "list_risk_signals",
    "list_actions",
    "execute_action",
    "check_action_status",
    "fetch_company_metrics",
    "fetch_annual_report",
    "submit_fact",
}


def _fetch_annual_report(runtime, code, year=None):
    """下载 → 切块 → 并库 → 重建索引。走的是内核认识的同一份 chunks 文件，
    不新增第二条检索通路。"""
    import json
    from dataclasses import asdict

    from retrieval.index import Retriever
    from retrieval.ingest import OUTPUT as CHUNK_FILE
    from retrieval.ingest import ingest as chunk_pdf
    from sources.cninfo import CninfoSource

    source = CninfoSource(code)
    reports = source.annual_reports(6)
    if not reports:
        raise ToolError(f"巨潮没有 {code} 的年报公告")
    full = [item for item in reports if "摘要" not in item.title] or reports
    if year:
        # 年份指报告期，不是发布日期。2025 年披露的是 2024 年报，按日期筛会筛错。
        matched = [item for item in full if year in item.title]
        if not matched:
            raise ToolError(f"没有 {year} 年度报告，可选：{[item.title for item in full]}")
        full = matched
    chosen = full[0]
    path = source.download(chosen)

    fresh = [asdict(chunk) for chunk in chunk_pdf([path])]
    kept = []
    if CHUNK_FILE.exists():
        for line in CHUNK_FILE.read_text(encoding="utf-8").splitlines():
            if not line.strip():
                continue
            item = json.loads(line)
            if item.get("doc_id") != path.stem:
                kept.append(item)
    with CHUNK_FILE.open("w", encoding="utf-8") as handle:
        for item in kept + fresh:
            handle.write(json.dumps(item, ensure_ascii=False) + "\n")

    retriever = Retriever()
    total = retriever.build()
    runtime._retriever = retriever
    return {
        "doc_id": path.stem,
        "title": chosen.title,
        "published": chosen.published,
        "pages": len({item["page"] for item in fresh}),
        "chunks": len(fresh),
        "indexed": total,
        "file": str(path.relative_to(BASE)),
    }


def _find_by_reference(runtime, reference, limit=5):
    """文号是跨来源的锚点。图里有就直接定位；图里没有就查语料，
    两条路都走，免得「图谱没收录」被误当成「这份决定不存在」。"""
    hits = {"graph": [], "corpus": []}
    for record in runtime.graph.subjects(RISK["公开文号"], Literal(reference)):
        kind = next(
            (
                str(kind).rsplit("#", 1)[-1]
                for kind in runtime.graph.objects(record, RDF.type)
                if str(kind).rsplit("#", 1)[-1] in ("行政处罚", "诉讼", "执行案件")
            ),
            None,
        )
        hits["graph"].append(
            {
                "id": str(record),
                "kind": kind,
                "subject": [
                    str(node).rsplit("#", 1)[-1]
                    for node in runtime.graph.objects(record, RISK["涉及主体"])
                ],
                "amount": _as_float(runtime.graph.value(record, RISK["涉案金额"])),
                "decided_on": _as_text(runtime.graph.value(record, RISK["决定日期"])),
                "disclosed_on": _as_text(runtime.graph.value(record, RISK["披露日期"])),
            }
        )
    retriever = runtime.retriever
    if retriever is not None:
        for chunk in retriever.search(reference, top_k=limit):
            hits["corpus"].append(
                {
                    "doc_id": chunk.get("doc_id"),
                    "page": chunk.get("page"),
                    "score": round(float(chunk.get("score", 0)), 3),
                    "text": str(chunk.get("text", ""))[:160],
                }
            )
    return {"reference": reference, "graph_hits": len(hits["graph"]), **hits}


def _read_excerpt(runtime, doc, line, span=1):
    """原文只有落在仓库里才读得到。行号越界直接说，不给近似值。"""
    path = Path(doc)
    target = path.resolve() if path.is_absolute() else (BASE / doc).resolve()
    root = BASE.resolve()
    if not str(target).startswith(str(root)):
        raise ToolError("只能读仓库内的原文")
    if not target.is_file():
        raise ToolError(f"找不到原文：{doc}")
    lines = target.read_text(encoding="utf-8").splitlines()
    if line < 1 or line > len(lines):
        raise ToolError(f"{doc} 共 {len(lines)} 行，取不到第 {line} 行")
    start = max(1, line - span)
    end = min(len(lines), line + span)
    return {
        "doc": str(target.relative_to(root)),
        "total_lines": len(lines),
        "start": start,
        "end": end,
        "lines": [
            {"no": index, "text": lines[index - 1].strip()} for index in range(start, end + 1)
        ],
    }


def _investigation_gaps(runtime, entity, start=None, end=None):
    """缺什么，结构化说清楚。模型据此决定查哪一份，而不是凭印象猜。"""
    from core.events import events_of

    period = {"start": start, "end": end} if start and end else None
    events = events_of(runtime.graph, entity, kinds=["行政处罚"], include_related=True)
    records = []
    for item in events:
        missing = []
        if not item["decided_on"]:
            missing.append("决定日")
        if not item["reference"]:
            missing.append("文号")
        if item["amount"] is None:
            missing.append("金额")
        if item["owner_pending"]:
            missing.append("受罚方")
        if period and item["decided_on"] is None:
            missing.append("期间归属")
        records.append(
            {
                "id": item["id"],
                "reference": item["reference"],
                "subject": item["subject"].rsplit("#", 1)[-1],
                "amount": item["amount"],
                "decided_on": item["decided_on"],
                "disclosed_on": item["disclosed_on"],
                "missing": missing,
                "evidence": item["evidence"],
            }
        )
    records.sort(key=lambda row: (-len(row["missing"]), row["id"]))
    return {
        "entity": entity,
        "period": period,
        "total": len(records),
        "with_gaps": sum(1 for row in records if row["missing"]),
        "records": records,
    }


def _submit_fact(runtime, arguments):
    """候选事实进待核队列，不进主图。写之前先确认原文那一行确实存在并读出片段，
    否则等于允许编造证据。"""
    from datetime import datetime

    from core.locate import _snippet

    doc = arguments["evidence_doc"]
    line = arguments["evidence_line"]
    path = BASE / doc if not Path(doc).is_absolute() else Path(doc)
    snippet = _snippet(path, line)
    item = {
        "submitted_at": datetime.now().isoformat(timespec="seconds"),
        "reference": arguments["reference"],
        "subject": arguments["subject"],
        "amount": arguments.get("amount"),
        "decided_on": arguments.get("decided_on"),
        "evidence_doc": doc,
        "evidence_line": line,
        "evidence_snippet": snippet,
        "reason": arguments["reason"],
        "status": "pending",
    }
    target = BASE / "data" / "review" / "candidates.jsonl"
    target.parent.mkdir(parents=True, exist_ok=True)
    with target.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(item, ensure_ascii=False) + "\n")
    return {"status": "pending", "queued": str(target.relative_to(BASE)), "fact": item}


def _as_float(value):
    return float(value) if value is not None else None


def _as_text(value):
    return str(value) if value is not None else None


def _hint(runtime, name, arguments, message):
    """给模型一条能立刻用的出路，而不是只说「错了」。

    实体 ID 猜错是常见失败，直接把候选还回去，比让它再试一轮便宜。
    """
    if "实体不存在" in message:
        raw = arguments.get("entity_id") or ""
        if raw.startswith("node_") or not raw:
            return {"tip": "先把公司全名交给 resolve_entity，用它的返回结果里带 risk# 前缀的 id"}
        found = runtime.resolver.resolve(raw)
        return {
            "candidates": [
                {"id": item["id"], "name": item["name"], "score": item["score"]}
                for item in found.get("candidates", [])[:3]
            ],
            "tip": "先用 resolve_entity 按公司全名取到合法 ID",
        }
    if "票据不存在" in message:
        return {"tip": "票据由 execute_action 返回，形如 动作_xxxxxxxx；未提交过的票据无法查询"}
    if "超出范围" in message or "长度超出范围" in message:
        return {"tip": "参数超出 schema 限制，按工具 input_schema 里的 min/max 收窄"}
    return None


class ToolError(Exception):
    """业务性失败：实体不存在、动作被拒。这类不该重试。"""


def _dispatch(runtime, name, arguments):
    if name == "resolve_entity":
        return runtime.resolver.resolve(arguments["keyword"])
    if name == "entity_profile":
        data = runtime.store.profile(arguments["entity_id"])
        if data is None:
            raise ToolError("实体不存在")
        return data
    if name == "ownership_chain":
        return runtime.store.holders_chain(arguments["entity_id"], arguments.get("max_depth", 3))
    if name == "related_events":
        from core.events import events_of

        return events_of(
            runtime.graph,
            arguments["entity_id"],
            include_related=arguments.get("depth", 1) > 0,
            depth=max(1, arguments.get("depth", 1)),
        )
    if name == "search_disclosure":
        return runtime.retriever.search(
            arguments["query"],
            top_k=arguments.get("top_k", 4),
            doc_id=arguments.get("doc_id"),
        )
    if name == "list_risk_signals":
        items = collect(runtime.graph, arguments["entity_id"])
        return [
            {**item, "evidence": _record_evidence(runtime.graph, item.get("refs") or [])}
            for item in items
        ]
    if name == "find_by_reference":
        return _find_by_reference(runtime, arguments["reference"], arguments.get("limit", 5))
    if name == "read_excerpt":
        return _read_excerpt(runtime, arguments["doc"], arguments["line"], arguments.get("span", 1))
    if name == "investigation_gaps":
        return _investigation_gaps(
            runtime, arguments["entity_id"], arguments.get("start"), arguments.get("end")
        )
    if name == "submit_fact":
        return _submit_fact(runtime, arguments)
    if name == "fetch_annual_report":
        return _fetch_annual_report(runtime, arguments["code"], arguments.get("year"))
    if name == "fetch_company_metrics":
        from core.ingest import ingest_metrics
        from sources.sina import SinaMetrics

        metrics = SinaMetrics().fetch(arguments["code"])
        if not metrics:
            raise ToolError(f"数据源没有返回 {arguments['code']} 的指标")
        company = arguments["entity_id"]
        node = URIRef(company)
        if (node, RDF.type, RISK["主体"]) not in runtime.graph:
            raise ToolError(f"{company} 不是主体节点，先 resolve_entity 按公司全名再取 id")
        ingest_metrics(runtime.graph, company, metrics)
        runtime.refresh_signals()
        return {
            "company": company,
            "period": metrics[0].period,
            "count": len(metrics),
            "metrics": [metric.as_dict() for metric in metrics],
        }
    if name == "web_search":
        from datetime import date

        from sources.web import search_web

        query = arguments["query"].strip()
        hits = search_web(query, arguments.get("count", 6))
        today = date.today().isoformat()
        return {
            "query": query,
            "engine": "so360",
            "count": len(hits),
            "hits": [
                {
                    **hit,
                    "evidence": [
                        {
                            "title": f"网页搜索·{hit['site']}",
                            "position": hit["url"],
                            "date": today,
                            "text": hit["snippet"][:160],
                        }
                    ],
                }
                for hit in hits
            ],
        }
    if name == "check_action_status":
        status = runtime.actions.status(arguments["ticket"])
        if status is None:
            raise ToolError(f"票据不存在：{arguments['ticket']}")
        return status
    if name == "list_actions":
        return runtime.actions.available(arguments["role"])
    if name == "execute_action":
        return runtime.actions.execute(
            arguments["action"],
            arguments["target"],
            arguments["reason"],
            arguments["role"],
            arguments.get("confirmed", False),
        )
    raise ToolError(f"工具 {name} 未实现")


def call_tool(runtime, name, arguments):
    """按名字分派。未知工具、非法参数、权限不足都返回结构化错误，不抛异常。

    只有瞬时故障才抛 TransientError，交给上层重试；业务性失败一律结构化返回，
    因为重试也改不了参数错。
    """
    schema = next((tool for tool in TOOLS if tool["name"] == name), None)
    if schema is None:
        return {"ok": False, "error": f"未注册的工具 {name}"}
    try:
        _check(schema["input_schema"], arguments)
    except ValueError as error:
        return {"ok": False, "error": str(error), "hint": _hint(runtime, name, arguments, str(error))}

    guard = runtime.lock if name in GRAPH_TOOLS else nullcontext()
    try:
        with guard:
            data = _dispatch(runtime, name, arguments)
    except (ToolError, ValueError, LookupError) as error:
        return {"ok": False, "error": str(error), "hint": _hint(runtime, name, arguments, str(error))}
    except (OSError, TimeoutError, ConnectionError) as error:
        raise TransientError(f"{name} 瞬时失败：{error}") from error
    except Exception as error:
        # 工具内部的意外不该终止整场调查。转成结构化错误让模型自己改参数或换路，
        # 上层只对瞬时故障重试，对业务失败不重试。
        return {
            "ok": False,
            "error": f"{type(error).__name__}: {error}",
            "hint": f"这个工具内部出错，不要原样重试。换个思路或换参数再试一次。",
        }

    # 动作被拒是正常业务结果，原样返回，不算工具故障。
    if name == "execute_action" and isinstance(data, dict) and data.get("ok") is False:
        return data
    return {"ok": True, "data": data}
