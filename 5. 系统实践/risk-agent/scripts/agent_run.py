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
# 「不存在重复受罚风险」里也含「重复受罚」，必须先判否定再判肯定。
NEGATED = ("不存在", "未发现", "没有", "未构成", "不构成", "无重复", "不足以认定")
CLEAR = ("未发现", "无记录", "仅有 1", "仅一次", "只有一条", "均未")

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
    # 不依赖段落标题：模型有时给四段，有时只给一行标签。
    # 标签在全文里找，结论正文取标签之后的内容。
    label_pos = re.search(r"风险判断\s*[：:]", text)
    if label_pos:
        verdict_text = text[label_pos.start() : label_pos.start() + 900]
    else:
        found = re.search(r"#+\s*结论\s*\n(.*?)(?:\n#+|\Z)", text, re.S)
        verdict_text = found.group(1).strip() if found else text[-900:]

    # 优先读模型自己给出的标签。猜中文语义猜不准，也不该猜。
    label = re.search(r"风险判断\s*[：:]\s*(有风险|无风险|材料不足)", verdict_text)
    if label:
        verdict = {"有风险": "有风险", "无风险": "无风险", "材料不足": "待核"}[label.group(1)]
        judged_by = "模型自报标签"
    else:
        # 没按格式输出时退回关键词，并记下来——格式遵循率本身是个指标。
        first = re.split(r"[。；\n]", verdict_text.strip(), maxsplit=1)[0]
        if any(word in first for word in INSUFFICIENT):
            verdict = "待核"
        elif any(word in first for word in NEGATED):
            verdict = "无风险"
        elif any(word in first for word in REPEAT):
            verdict = "有风险"
        else:
            verdict = "无风险"
        judged_by = "格式缺失，退回关键词"
    first = re.split(r"[。；\n]", verdict_text.strip(), maxsplit=1)[0]

    calls = len(re.findall(r"命中检查点|成功|失败", text))
    tokens = re.findall(r"tokens=(\d+)/", text)
    return {
        "case": folder.name,
        "question": question,
        "verdict": verdict,
        "exit_code": proc.returncode,
        "ms": elapsed,
        "tool_events": calls,
        "tokens": int(tokens[-1]) if tokens else 0,
        "judged_by": judged_by,
        "first_sentence": first[:120],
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
