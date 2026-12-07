"""更正回放：金额更正前后，同一案件的结论差异。

不调模型——用确定性报告，两版之间的差异只可能来自事实变化，不是措辞漂移。
"""
from __future__ import annotations

import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import json  # noqa: E402

from agents.report import build  # noqa: E402
from core.events import penalty_summary  # noqa: E402
from core.graph_rdf import RISK  # noqa: E402
from core.runtime import Runtime  # noqa: E402
from scripts.verify_case import CASE, build_graph  # noqa: E402

BEFORE = {"D-A", "D-B", "D-C", "D-D"}
AFTER = {"D-A-correction", "D-B", "D-C", "D-D"}


def _runtime(graph, name):
    path = CASE / f"{name}.ttl"
    graph.serialize(path, format="turtle")
    return Runtime([path])


def _money(value):
    return f"{value / 10_000:.0f} 万"


def main():
    facts = json.loads((CASE / "facts.json").read_text(encoding="utf-8"))
    company = str(RISK["case_H1"])

    before_graph = build_graph(facts, BEFORE)
    after_graph = build_graph(facts, AFTER)

    before = penalty_summary(before_graph, company)
    after = penalty_summary(after_graph, company)

    print("同一主体 H1 的处罚统计")
    print(f"  更正前  {before['count']} 份，已知 {_money(before['known_total'])}")
    print(f"  更正后  {after['count']} 份，已知 {_money(after['known_total'])}")

    changed = before["known_total"] != after["known_total"]
    print(f"  金额{'发生变化' if changed else '未变化'}")
    if before["count"] == after["count"] and changed:
        print("  份数未增，只有金额被替换——这正是更正该有的样子")

    print("\n报告版本")
    for label, graph in (("更正前", before_graph), ("更正后", after_graph)):
        runtime = _runtime(graph, f"build_{label}")
        report = build(runtime, company)
        version = report["stats"].get("signals", 0)
        print(f"  {label}：{len(report['markdown'])} 字，信号 {version} 条")

    print("\n原文依据")
    for fact_id in ("D-A", "D-A-correction"):
        fact = next(item for item in facts["facts"] if item["id"] == fact_id)
        print(f"  {fact_id}  {fact['source']}  {fact['evidence']}")

    ok = before["count"] == after["count"] == 1 and after["known_total"] == 600_000
    print(f"\n{'通过' if ok else '失败'}")
    return 0 if ok else 1


if __name__ == "__main__":
    sys.exit(main())
