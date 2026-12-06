"""批量模型调查：逐家跑 agent，结果和审计一起落盘。

用途不是生成十份报告，是看同一套规则在不同业务形态上的表现是否站得住。
"""
from __future__ import annotations

import sys
import traceback
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from rdflib import Namespace  # noqa: E402

from agents.investigator import render, run  # noqa: E402
from agents.model_adapter import minimax_reply  # noqa: E402
from core.env import load_env  # noqa: E402
from core.runtime import Runtime  # noqa: E402

RISK = Namespace("http://example.org/risk#")
DATA = BASE / "data" / "cninfo" / "2025" / "graph.ttl"
OUTPUT = BASE / "data" / "reports" / "survey"


def main(codes):
    load_env()
    runtime = Runtime([DATA])
    OUTPUT.mkdir(parents=True, exist_ok=True)
    for code in codes:
        node = RISK[code]
        name = str(runtime.graph.value(node, RISK["名称"]) or code)
        print(f"\n=== {code} {name}")
        evidence = {}
        try:
            answer = run(f"{name}有哪些风险？", minimax_reply, runtime, evidence, 10)
            text = render(answer, evidence)
        except (ValueError, RuntimeError) as error:
            print(f"  失败：{error}")
            (OUTPUT / f"{code}.error.txt").write_text(
                f"{error}\n\n{traceback.format_exc()}", encoding="utf-8"
            )
            continue
        (OUTPUT / f"{code}.md").write_text(text, encoding="utf-8")
        print(f"  完成，{len(evidence)} 条证据")


if __name__ == "__main__":
    main(sys.argv[1:] or ["node_C06", "node_C08", "node_C03", "node_C10"])
