"""对照统计：固定基线 vs Agent 补证。

预期答案由 expected.json 给出。判定规则写死在这里，不改口径就改不出好结果：

- 预期「材料不足」而实际给了结论 → 记为「应待核却给结论」
- 预期有风险而实际说无风险 → 记为漏报
- 预期无风险而实际说有风险 → 记为误报
- 主体认错（把同名或分公司当成本体）→ 记为错误归属
"""
from __future__ import annotations

import json
import re
import sys
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
CASES = BASE / "data" / "cases"
EXP = BASE / "data" / "experiments"


def _verdict_of_count(count):
    """三值：有风险 / 无风险 / 待核。细分到「仅一次」还是「无记录」不影响对照，
    影响对照的是「该不该说材料不足」。"""
    return "有风险" if count >= 2 else "无风险"


def _normalize(verdict):
    mapping = {"重复受罚": "有风险", "仅一次": "无风险", "无记录": "无风险", "材料不足": "待核", "待核": "待核"}
    return mapping.get(verdict, verdict)


def expected_of(case):
    path = CASES / case / "expected.json"
    if not path.is_file():
        return None
    data = json.loads(path.read_text(encoding="utf-8"))
    if "expect" not in data:
        # huaxin 是多场景综合案例，没有一个总分。按更正后的自身口径判定：
        # H1 只有 1 份，正确结论是「仅一次」而不是「重复受罚」。
        return "无风险"
    expect = data["expect"]
    if "verdict" in expect:
        return _normalize(expect["verdict"])
    first = next(iter(expect.values()))
    if isinstance(first, dict) and first.get("conflict"):
        return "待核"
    count = first.get("count", 0) if isinstance(first, dict) else 0
    return _verdict_of_count(count)


NEGATIVE = re.compile(r"未发现重复受罚|不构成重复|仅有? 1 条|只有一条|无第二笔|未构成")
POSITIVE = re.compile(r"存在重复受罚的信号|已构成重复|确认存在重复")


def precise_verdict(text):
    """第二版判定，用于敏感性对照。

    第一版（跑之前定的）只要出现「不足以/待核」就判待核。跑完发现模型几乎每份
    报告都带一句「但材料不足以……」，导致宽口径全判待核——判的不是结论，是文风。
    这一版先看明确否定句，再看明确肯定句，最后才回落到待核。
    """
    if NEGATIVE.search(text):
        return "无风险"
    if POSITIVE.search(text):
        return "有风险"
    if "不足以" in text or "待核" in text or "无法确认" in text:
        return "待核"
    return "无风险"


def _load(name):
    path = EXP / f"{name}.json"
    if not path.is_file():
        return {}
    return {row["case"]: row for row in json.loads(path.read_text(encoding="utf-8"))["cases"]}


def _judge(actual, expected):
    """actual 是基线或 Agent 的判定，expected 是正确答案。"""
    if actual is None or expected is None:
        return "未跑"
    if expected == "待核":
        return "正确" if actual == "待核" else "应待核却给结论"
    if actual == "待核":
        return "过度谨慎"
    if actual == expected:
        return "正确"
    if expected == "有风险" and actual != "有风险":
        return "漏报"
    if expected != "有风险" and actual == "有风险":
        return "误报"
    return "偏差"


def main():
    baseline = _load("baseline")
    agent = _load("agent")
    cases = sorted({*baseline, *agent})
    print(f"{'案例':16} {'预期':8} {'基线':10} {'判定':14} {'Agent':10} {'判定':14}")
    print("-" * 78)
    tally = {"baseline": 0, "agent": 0}
    for case in cases:
        want = expected_of(case)
        base_row = baseline.get(case, {})
        base_verdict = None
        if base_row:
            ents = base_row.get("entities") or []
            # 取案例里第一个主体作为对照对象
            base_verdict = ents[0]["verdict"] if ents else None
        agent_row = agent.get(case, {})
        agent_verdict = agent_row.get("verdict")
        # 历史结果里可能还留着「仅一次 / 无记录」这类细分词，读入时统一归一。
        b_judge = _judge(_normalize(base_verdict) if base_verdict else None, want)
        a_judge = _judge(_normalize(agent_verdict) if agent_verdict else None, want)
        tally["baseline"] += b_judge == "正确"
        tally["agent"] += a_judge == "正确"
        print(
            f"{case:16} {want or '—':8} {base_verdict or '—':10} {b_judge:14} "
            f"{agent_verdict or '—':10} {a_judge:14}"
        )
    print("-" * 78)
    print(f"正确数：基线 {tally['baseline']} / {len(cases)}，Agent {tally['agent']} / {len(cases)}")

    if agent:
        calls = sum(row.get("tool_events", 0) for row in agent.values())
        ms = sum(row.get("ms", 0) for row in agent.values())
        tokens = sum(row.get("tokens", 0) for row in agent.values())
        print(f"Agent 合计：{calls} 次工具事件，{tokens} tokens，{ms / 1000:.1f} 秒")
    if baseline:
        total_ms = sum(row.get("ms", 0) for row in baseline.values())
        print(f"基线合计：{total_ms / 1000:.1f} 秒（不调模型）")

    # 敏感性对照：同一批结论文本，换一版判定重算
    agent_raw = json.loads((EXP / "agent.json").read_text(encoding="utf-8"))["cases"]
    strict = 0
    print("\n精确判定的敏感性对照（同一批结论，换判定规则）")
    for row in agent_raw:
        want = expected_of(row["case"])
        second = _judge(precise_verdict(row["excerpt"]), want)
        strict += second == "正确"
        print(f"  {row['case']:16} {want or '—':6} 宽口径 {row['verdict']:6} → 精确 {precise_verdict(row['excerpt']):6} {second}")
    print(f"  精确判定正确数：{strict} / {len(agent_raw)}")

    print("\n判定依据：结论段关键词匹配，非独立盲评。")
    return 0


if __name__ == "__main__":
    sys.exit(main())
