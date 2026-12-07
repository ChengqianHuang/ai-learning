"""校验图谱是否满足 SHACL 约束。

运行时不跑校验：全图一遍要两三秒，会把 agent 的每一轮拖慢。放在发布前和改动本体之后跑。

用法：
    python -m scripts.validate                          # 校验默认图谱
    python -m scripts.validate data/real/graph.ttl      # 校验指定文件
    python -m scripts.validate --strict                 # warning 也算失败
"""
from __future__ import annotations

import sys
from collections import Counter
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

import pyshacl  # noqa: E402
from rdflib import Graph  # noqa: E402

from core.ontology import load_shapes, load_tbox  # noqa: E402

DEFAULT = BASE / "data" / "cninfo" / "2025" / "graph.ttl"


def check(path: Path, strict=False):
    graph = load_tbox()
    graph.parse(path, format="turtle")
    # strict 时把 warning 也当成失败：allow_warnings=False 会让它们进 conforms。
    conforms, _, text = pyshacl.validate(
        graph, shacl_graph=load_shapes(), inference="rdfs", allow_warnings=not strict
    )
    violations = text.count("Constraint Violation")
    warnings = text.count("Constraint Warning")
    lines = [line.strip() for line in text.splitlines() if line.strip().startswith(("Constraint", "Message:"))]
    return {
        "conforms": conforms,
        "violations": violations,
        "warnings": warnings,
        "lines": lines[:10],
    }


def main(argv):
    strict = "--strict" in argv
    targets = [Path(arg) for arg in argv if not arg.startswith("-")] or [DEFAULT]
    failed = False
    for target in targets:
        if not target.is_file():
            print(f"文件不存在：{target}")
            failed = True
            continue
        outcome = check(target, strict)
        mark = "通过" if outcome["conforms"] else "失败"
        print(
            f"{target.name}: {mark}"
            f"（违规 {outcome['violations']}，警告 {outcome['warnings']}）"
        )
        for line in outcome["lines"]:
            print(f"  {line[:96]}")
        failed = failed or not outcome["conforms"]
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
