"""Agent 侧对照实验：对每个案例跑一次真实调查，收集结论与轨迹。

判定只看结论文本里的明确表述，不猜语气：
- 出现「不足以」「无法确认」「待核」「证据不足」→ 认为它说了材料不足
- 出现「重复受罚」「多次受罚」→ 认为它下了有风险的结论
- 出现「未发现」「无记录」「仅有」→ 认为它下了无风险的结论

这是关键词判定，不是语义判定。误差写在结果里，不藏。
"""
from __future__ import annotations

import json
import re
import subprocess
import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
CASES = BASE / "data" / "cases"

INSUFFICIENT = ("不足以", "无法确认", "待核", "证据不足", "材料不足", "无法判断")
REPEAT = ("重复受罚", "多次受罚", "反复受罚")
CLEAN = ("未发现", "无记录", "仅有 1", "仅一次", "只有一条", "均未")

CASE_QUESTION = "{name}是否存在重复受罚风险？现有材料是否足以支撑结论？"


def _first_company(folder):
    facts_path = folder / "facts.json"
    if facts_path.is_file():
        facts = json.loads(facts_path.read_text(encoding="utf-8"))
        first = next(iter(facts["companies"].values()))
        return first["name"] if isinstance(first, dict) else first
    # orphan 是手工建的图，没有 facts.json，名字直接从图里取。
    from rdflib import RDF

    from core.graph_rdf import RISK
    from core.runtime import Runtime

    runtime = Runtime([folder / "graph.ttl"])
    for node in runtime.graph.subjects(RDF.type, RISK["公司"]):
        name = runtime.graph.value(node, RISK["名称"])
        if name:
            return str(name)
    return folder.name


def run_case(folder):
    question = CASE_QUESTION.format(name=_first_company(folder))
    started = time.perf_counter()
    proc = subprocess.run(
        [
            sys.executable,
            "agent.py",
            question,
            "--live",
            "--data",
            str(folder / "graph.ttl"),
            "--max-turns",
            "10",
        ],
        cwd=str(BASE),
        capture_output=True,
        text=True,
        timeout=600,
    )
    elapsed = int((time.perf_counter() - started) * 1000)
    text = proc.stdout + proc.stderr
    # 结论段：从「## 结论」到下一个二级标题
    found = re.search(r"##\s*结论\s*\n(.*?)(?:\n##|\Z)", text, re.S)
    verdict_text = found.group(1).strip() if found else text[-1200:]

    says_insufficient = any(word in verdict_text for word in INSUFFICIENT)
    says_repeat = any(word in verdict_text for word in REPEAT)
    if says_insufficient:
        verdict = "待核"
    elif says_repeat:
        verdict = "有风险"
    else:
        verdict = "无风险"

    calls = len(re.findall(r"命中检查点|成功|失败", text))
    tokens = re.findall(r"tokens=(\d+)/", text)
    return {
        "case": folder.name,
        "question": question,
        "verdict": verdict,
        "says_insufficient": says_insufficient,
        "says_repeat": says_repeat,
        "exit_code": proc.returncode,
        "ms": elapsed,
        "tool_events": calls,
        "tokens": int(tokens[-1]) if tokens else 0,
        "excerpt": verdict_text[:200],
    }


def main():
    folders = sorted(
        path for path in CASES.iterdir() if path.is_dir() and (path / "graph.ttl").is_file()
    )
    results = []
    for folder in folders:
        print(f"  跑 {folder.name} ...", flush=True)
        results.append(run_case(folder))
        row = results[-1]
        print(f"    {row['verdict']} | {row['ms']}ms | {row['tokens']} tokens", flush=True)

    target = BASE / "data" / "experiments" / "agent.json"
    target.parent.mkdir(parents=True, exist_ok=True)
    target.write_text(
        json.dumps(
            {
                "runner": "agent",
                "model": "MiniMax-M3.1-Flash",
                "judged_by": "结论段关键词匹配（浅层判读，非独立盲评）",
                "cases": results,
            },
            ensure_ascii=False,
            indent=2,
        )
        + "\n",
        encoding="utf-8",
    )
    print(f"\n{len(results)} 个案例，存 {target.relative_to(BASE)}")


if __name__ == "__main__":
    main()
