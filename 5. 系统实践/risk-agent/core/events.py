"""事件查询：报告和 Agent 共用。

两个入口各写一套查询，同一份数据会给出两份事实清单。这里收成一个入口，
按事件类层次取，缺日期照样返回（标出「日期未确证」），多事由全列。

关联范围只走两条显式关系：:分支机构 和 :持股 的一层子公司。
不沿着名义持有或无向图乱走——那会把托管人代持的公司连成一串。
"""
from __future__ import annotations

from collections import defaultdict

from rdflib import RDF, URIRef

from core.graph_rdf import RISK

EVENT_KINDS = ("诉讼", "行政处罚", "执行案件", "经营异常", "舆情事件")


def _kind_of(graph, record):
    for kind in graph.objects(record, RDF.type):
        name = str(kind).rsplit("#", 1)[-1]
        if name in EVENT_KINDS:
            return name
    return None


def _as_node(entity):
    return entity if isinstance(entity, URIRef) else URIRef(str(entity))


def scope_of(graph, entity, depth=1):
    """主体自身 + 分支机构 + 一层控股子公司，带进入方式。"""
    anchor = _as_node(entity)
    found = {str(anchor): "自身"}
    for node in graph.subjects(RISK["分支机构"], anchor):
        found.setdefault(str(node), "分支机构")
    frontier = [anchor]
    for _ in range(depth):
        nxt = []
        for parent in frontier:
            for child in graph.objects(parent, RISK["被投公司"]):
                key = str(child)
                if key not in found:
                    found[key] = "子公司"
                    nxt.append(key)
        frontier = nxt
    return found


def _evidence_of(graph, record):
    items = []
    for node in graph.objects(record, RISK["来源"]):
        items.append(
            {
                "title": str(graph.value(node, RISK["文档标题"]) or ""),
                "position": str(graph.value(node, RISK["文档位置"]) or ""),
                "date": str(graph.value(node, RISK["取得日期"]) or ""),
            }
        )
    return items


def _shape(graph, record, subject):
    decided = graph.value(record, RISK["决定日期"])
    disclosed = graph.value(record, RISK["披露日期"])
    event_date = graph.value(record, RISK["事件日期"])
    amounts = {float(value) for value in graph.objects(record, RISK["涉案金额"])}
    amount = max(amounts) if len(amounts) == 1 else None
    conflict = len(amounts) > 1
    reasons = [str(value) for value in graph.objects(record, RISK["事由"])]
    pending = graph.value(record, RISK["归属待核"])
    return {
        "id": str(record),
        "kind": _kind_of(graph, record),
        "name": str(graph.value(record, RISK["记录名称"]) or "") or None,
        "state": str(graph.value(record, RISK["事件状态"]) or "") or None,
        "subject": str(subject),
        "decided_on": str(decided) if decided is not None else None,
        "disclosed_on": str(disclosed) if disclosed is not None else None,
        "event_date": str(event_date) if event_date is not None else None,
        "date_note": "日期未确证" if event_date is None else None,
        "reasons": reasons,
        "amount": float(amount) if amount is not None else None,
        "amount_conflict": sorted(amounts) if conflict else None,
        "reference": str(graph.value(record, RISK["公开文号"]) or "") or None,
        "owner_pending": bool(pending) if pending is not None else False,
        "evidence": _evidence_of(graph, record),
    }


def events_of(graph, entity, kinds=None, include_related=False, depth=1):
    """按主体取事件。include_related 时把分支机构与子公司的事件一并带上。"""
    scopes = scope_of(graph, entity, depth) if include_related else {entity: "自身"}
    wanted = set(kinds or EVENT_KINDS)
    collected = {}
    for subject, relation in scopes.items():
        # scope_of 的键是字符串，图里是 URIRef，直接拿去查匹配不到。
        for record in graph.subjects(RISK["涉及主体"], URIRef(subject)):
            if _kind_of(graph, record) not in wanted:
                continue
            key = str(record)
            if key in collected:
                collected[key]["scopes"].append({"subject": subject, "relation": relation})
                continue
            item = _shape(graph, record, subject)
            item["scopes"] = [{"subject": subject, "relation": relation}]
            collected[key] = item
    return list(collected.values())


def penalty_summary(graph, entity, period=None, basis="decided", include_related=False):
    """处罚统计。口径与 rules/exposure.py 的 RepeatOffense 保持一致：

    按决定 IRI 去重；多受罚方共用的决定金额不分摊；缺日期不参与期间过滤。
    """
    events = events_of(graph, entity, kinds=["行政处罚"], include_related=include_related)
    start = (period or {}).get("start")
    end = (period or {}).get("end")
    field = "decided_on" if basis == "decided" else "disclosed_on"

    kept, undated = [], []
    scoped = bool(start and end)
    for item in events:
        moment = item[field]
        if moment is None:
            # 只有真的按期间筛时才把缺日期的单列；累计口径下它们照常计入。
            if scoped:
                undated.append(item)
                continue
            kept.append(item)
            continue
        if scoped and not (start <= moment < end):
            continue
        kept.append(item)

    known = sum(item["amount"] for item in kept if item["amount"] is not None)
    unknown = sum(1 for item in kept if item["amount"] is None)
    shared = [item for item in kept if len({scope["subject"] for scope in item["scopes"]}) > 1]
    return {
        "count": len(kept),
        "known_total": known,
        "unknown_count": unknown,
        "shared_count": len(shared),
        "undated": undated,
        "events": kept,
        "basis": basis,
        "period": period,
    }
