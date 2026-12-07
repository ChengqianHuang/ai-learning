"""固定检索基线：只查图和规则，不做补证。

这是对照实验的一半。它的流程写死：

1. 列出主体
2. 直接按规则算份数与金额
3. 有信号就说有，没有就说没有

它不会说「材料不足」。缺决定日就跳过，缺金额就当没金额——**不问这些字段
该不该有**。这正是要拿来和 Agent 比的地方：Agent 会停在缺口上，它不会。
"""
from __future__ import annotations

import json
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from rdflib import RDF  # noqa: E402

from core.events import penalty_summary  # noqa: E402
from core.graph_rdf import RISK  # noqa: E402
from core.runtime import Runtime  # noqa: E402

CASES = BASE / "data" / "cases"


def judge(graph_path):
    runtime = Runtime([Path(graph_path)])
    graph = runtime.graph
    rows = []
    for node in graph.subjects(RDF.type, RISK["公司"]):
        name = str(graph.value(node, RISK["名称"]) or "")
        stats = penalty_summary(graph, str(node), include_related=True)
        if stats["count"] >= 2:
            verdict = "重复受罚"
        elif stats["count"] == 1:
            verdict = "仅一次"
        else:
            verdict = "无记录"
        rows.append(
            {
                "entity": name,
                "verdict": verdict,
                "count": stats["count"],
                "known": stats["known_total"],
                "unknown": stats["unknown_count"],
                "says_insufficient": False,
            }
        )
    return {"case": Path(graph_path).parent.name, "entities": rows}


def main():
    cases = sorted(path.parent.name for path in CASES.glob("*/graph.ttl"))
    output = []
    started = time.perf_counter()
    for case in cases:
        started_case = time.perf_counter()
        result = judge(CASES / case / "graph.ttl")
        result["ms"] = int((time.perf_counter() - started_case) * 1000)
        result["calls"] = 0
        output.append(result)
        print(f"  {case}: {len(result['entities'])} 个主体，{result['ms']}ms")
    total = int((time.perf_counter() - started) * 1000)
    target = BASE / "data" / "experiments" / "baseline.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps({"runner": "baseline", "cases": output, "total_ms": total}, ensure_ascii=False, indent=2)
        + "\n",
        encoding="utf-8",
    )
    print(f"\n{len(output)} 个案例，总计 {total}ms，存 {target.relative_to(BASE)}")


if __name__ == "__main__":
    main()
