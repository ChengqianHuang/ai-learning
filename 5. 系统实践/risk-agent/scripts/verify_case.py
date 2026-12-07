"""用虚构案例验证处罚口径。

纯确定性验证，不调模型：读 facts.json 建图，按场景逐步放开事实，
对比 expected.json 里的预期值。

关键约定：同一文号的转载、更正归到**同一个决定节点**。
按 IRI 去重只在节点已归一时有效，节点不归一的话转载就会变成一次新处罚。
这条在真实数据里也一样——一份决定可能被多个 URL 披露。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from decimal import Decimal  # noqa: E402

from rdflib import RDF, XSD, Literal, URIRef  # noqa: E402

from core.events import penalty_summary  # noqa: E402
from core.graph_rdf import RISK  # noqa: E402
from core.ontology import load_tbox  # noqa: E402
from rules.exposure import RepeatOffense  # noqa: E402

CASE = BASE / "data" / "cases" / "huaxin"


def _decimal(value):
    return Literal(str(Decimal(str(value)).quantize(Decimal("0.01"))), datatype=XSD.decimal)


def _date(value):
    return Literal(value, datatype=XSD.date)


def build_graph(facts, inputs):
    """按 reference 归一决定节点：转载补证据，更正换值，都不新增决定。"""
    graph = load_tbox()
    subjects = {}
    for code, info in facts["companies"].items():
        node = RISK[f"case_{code}"]
        subjects[code] = node
        graph.add((node, RDF.type, RISK["公司"]))
        graph.add((node, RISK["名称"], Literal(info["name"])))

    # 分行隶属总行，按名称前缀即可判定，材料里也是这样写的。
    graph.add((subjects["H2"], RISK["分支机构"], subjects["H1"]))

    for fact in facts["facts"]:
        if fact["id"] not in inputs:
            continue
        # 同一文号 = 同一份决定
        record = RISK[f"case_decision_{fact['reference']}"]
        graph.add((record, RDF.type, RISK["行政处罚"]))
        graph.add((record, RISK["记录名称"], Literal(fact["reference"])))
        graph.add((record, RISK["公开文号"], Literal(fact["reference"])))
        graph.add((record, RISK["涉及主体"], subjects[fact["subject"]]))
        graph.add((record, RISK["事由"], Literal(fact["reason"])))
        # 更正会覆盖金额：graph.set 语义正是「同一属性只留一个值」。
        if fact["amount"] is not None:
            graph.set((record, RISK["涉案金额"], _decimal(fact["amount"])))
        if fact["decided_on"]:
            graph.set((record, RISK["决定日期"], _date(fact["decided_on"])))
        if fact["disclosed_on"]:
            graph.set((record, RISK["披露日期"], _date(fact["disclosed_on"])))
        evidence = RISK[f"case_evidence_{fact['id']}"]
        graph.add((evidence, RDF.type, RISK["证据"]))
        graph.add((evidence, RISK["文档标题"], Literal(fact["source"])))
        graph.add((evidence, RISK["文档位置"], Literal(fact["evidence"])))
        graph.add((evidence, RISK["取得日期"], _date("2026-12-07")))
        graph.add((record, RISK["来源"], evidence))
    return graph


def _actual(graph, code):
    result = penalty_summary(graph, str(RISK[f"case_{code}"]))
    return {
        "count": result["count"],
        "known_total": result["known_total"],
        "unknown": result["unknown_count"],
    }


def check(scenario, graph, facts):
    expect = scenario["expect"]
    period = scenario.get("period")
    problems = []

    if period:
        result = penalty_summary(
            graph,
            str(RISK["case_H1"]),
            {"start": period["start"], "end": period["end"]},
            basis=period["basis"],
            include_related="分支机构" in scenario.get("scope", ""),
        )
        combined = {
            "count": result["count"],
            "known_total": result["known_total"],
            "unknown": result["unknown_count"],
        }
        if "combined" in expect:
            for key, value in expect["combined"].items():
                if combined.get(key) != value:
                    problems.append(f"combined.{key}: 预期 {value}，实际 {combined.get(key)}")
        for code, want in expect.items():
            if not code.startswith("H"):
                continue
            got = penalty_summary(
                graph,
                str(RISK[f"case_{code}"]),
                {"start": period["start"], "end": period["end"]},
                basis=period["basis"],
            )
            for key in ("count", "known_total"):
                if key in want and got[key] != want[key]:
                    problems.append(f"{code}.{key}: 预期 {want[key]}，实际 {got[key]}")
        return problems

    for code, want in expect.items():
        if not code.startswith("H"):
            continue
        got = _actual(graph, code)
        for key, value in want.items():
            if got.get(key) != value:
                problems.append(f"{code}.{key}: 预期 {value}，实际 {got.get(key)}")

    signals = RepeatOffense().evaluate(graph)
    if "signal_emitted" in expect:
        emitted = len(signals) > 0
        if emitted != expect["signal_emitted"]:
            problems.append(f"signal_emitted: 预期 {expect['signal_emitted']}，实际 {emitted}")
        if emitted and expect.get("message_contains"):
            message = signals[0].message
            for fragment in expect["message_contains"]:
                if fragment not in message:
                    problems.append(f"message 缺「{fragment}」：{message}")
        if emitted and expect.get("severity"):
            if signals[0].severity != expect["severity"]:
                problems.append(f"severity: 预期 {expect['severity']}，实际 {signals[0].severity}")
    return problems


def main():
    facts = json.loads((CASE / "facts.json").read_text(encoding="utf-8"))
    expected = json.loads((CASE / "expected.json").read_text(encoding="utf-8"))
    failed = 0
    for scenario in expected["scenarios"]:
        graph = build_graph(facts, set(scenario["inputs"]))
        problems = check(scenario, graph, facts)
        mark = "通过" if not problems else "失败"
        print(f"步骤 {scenario['step']} {scenario['title']}：{mark}")
        for problem in problems:
            print(f"    {problem}")
        failed += bool(problems)
    print(f"\n{len(expected['scenarios'])} 个场景，{failed} 个失败")
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
