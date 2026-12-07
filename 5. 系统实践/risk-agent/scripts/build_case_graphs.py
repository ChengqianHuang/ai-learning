"""把案例的候选事实转成图谱，供基线流程和 Agent 共用同一份输入。

两边输入必须一致，否则对照实验比的就不是流程，是数据。
"""
from __future__ import annotations

import json
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from scripts.verify_case import build_graph  # noqa: E402

CASES = BASE / "data" / "cases"


def main():
    total = 0
    for folder in sorted(path for path in CASES.iterdir() if path.is_dir()):
        facts_path = folder / "facts.json"
        if not facts_path.is_file():
            continue
        facts = json.loads(facts_path.read_text(encoding="utf-8"))
        # 全部事实都进图。同一文号在 build_graph 里落到同一个节点，
        # 更正覆盖、转载并存，不需要在这里预先筛掉。
        inputs = {fact["id"] for fact in facts["facts"]}
        graph = build_graph(facts, inputs, case_dir=folder)
        target = folder / "graph.ttl"
        graph.serialize(target, format="turtle")
        total += 1
        print(f"  {folder.name}: {len(inputs)} 条事实 → graph.ttl")
    print(f"\n生成 {total} 份图谱")


if __name__ == "__main__":
    main()
