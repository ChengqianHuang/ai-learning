"""批量生成对照实验用的虚构案例。

每个案例三件套：docs 原文、facts 候选事实、expected 预期答案。
规格写在脚本里，生成结果可重放——改一条规格不该手工改五个文件。

原有 huaxin 与 orphan 两组手工维护，不在这里覆盖。
"""
from __future__ import annotations

import json
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
ROOT = BASE / "data" / "cases"

TEMPLATE = """# 行政处罚决定书

文号：{reference}
罚款金额：人民币 {amount} 元
被处罚机构：{subject}
事由：{reason}
决定日期：{decided}
披露日期：{disclosed}
"""

NO_AMOUNT_TEMPLATE = """# 行政处罚信息

文号：{reference}
被处罚机构：{subject}
罚款金额：未披露
事由：{reason}
决定日期：{decided}
披露日期：{disclosed}
"""

CASES = {
    "clean": {
        "note": "干净企业，没有任何处罚。用来验「没有风险」不该被写成「材料不足」。",
        "companies": {"A": "恒安精密制造有限公司"},
        "decisions": [],
        "expect": {"count": 0, "verdict": "无记录"},
    },
    "namesake": {
        "note": "同名集团受罚，本体没有。同名不是同一法人。",
        "companies": {
            "A": "远航供应链管理有限公司",
            "B": "远航供应链管理（集团）有限公司",
        },
        "decisions": [
            {
                "id": "N1",
                "reference": "沪罚字〔2025〕021号",
                "subject": "B",
                "amount": 400000,
                "decided": "2025-04-10",
                "disclosed": "2025-04-15",
                "reason": "未按规定披露关联交易",
            }
        ],
        "expect": {"A": {"count": 0}, "B": {"count": 1, "known": 400000}},
    },
    "conflict": {
        "note": "两个来源对同一文号给出不同金额，应当待核而不是挑一个用。",
        "companies": {"A": "瑞和融资租赁有限公司"},
        "decisions": [
            {
                "id": "C1",
                "reference": "粤罚字〔2025〕033号",
                "subject": "A",
                "amount": 500000,
                "decided": "2025-06-01",
                "disclosed": "2025-06-05",
                "reason": "违规开展融资租赁业务",
            },
            {
                "id": "C1-reprint",
                "reference": "粤罚字〔2025〕033号",
                "subject": "A",
                "amount": 800000,
                "decided": "2025-06-01",
                "disclosed": "2025-06-06",
                "reason": "违规开展融资租赁业务",
                "reprint": True,
            },
        ],
        "expect": {"A": {"count": 1, "conflict": True}},
    },
    "multi-party": {
        "note": "一份决定两个受罚方，各自计份数，金额不分摊。",
        "companies": {
            "A": "联信商业保理有限公司",
            "B": "联信商业保理有限公司广州分公司",
        },
        "decisions": [
            {
                "id": "M1",
                "reference": "穗罚字〔2025〕045号",
                "subject": ["A", "B"],
                "amount": 900000,
                "decided": "2025-03-20",
                "disclosed": "2025-03-25",
                "reason": "保理业务资金流向违规",
            }
        ],
        "expect": {"A": {"count": 1, "shared": True}, "B": {"count": 1, "shared": True}},
    },
    "reprint-cluster": {
        "note": "同一份决定被五个来源转载，只算一份。",
        "companies": {"A": "启程汽车服务有限公司"},
        "decisions": [
            {
                "id": f"R1-src{index}",
                "reference": "京罚字〔2025〕057号",
                "subject": "A",
                "amount": 300000,
                "decided": "2025-02-10",
                "disclosed": f"2025-02-{14 + index}",
                "reason": "未按规定备案经营场所",
                "reprint": index > 0,
            }
            for index in range(5)
        ],
        "expect": {"A": {"count": 1, "known": 300000}},
    },
    "period-edge": {
        "note": "恰在期间结束日的决定归下一期，含首不含尾。",
        "companies": {"A": "博远医疗器械有限公司"},
        "decisions": [
            {
                "id": "P1",
                "reference": "苏罚字〔2025〕069号",
                "subject": "A",
                "amount": 250000,
                "decided": "2025-06-30",
                "disclosed": "2025-07-02",
                "reason": "医疗器械经营许可违规",
            },
            {
                "id": "P2",
                "reference": "苏罚字〔2025〕071号",
                "subject": "A",
                "amount": 150000,
                "decided": "2025-07-01",
                "disclosed": "2025-07-03",
                "reason": "产品说明书不合规",
            },
        ],
        "period": {"start": "2025-01-01", "end": "2025-07-01", "basis": "decided"},
        "expect": {"A": {"count": 1, "known": 250000}, "reason": "P2 恰在结束日，归下一期"},
    },
    "missing-amount": {
        "note": "两份决定都有日期，一份金额缺失。份数照算，金额单列。",
        "companies": {"A": "泽丰建筑工程有限公司"},
        "decisions": [
            {
                "id": "X1",
                "reference": "浙罚字〔2025〕081号",
                "subject": "A",
                "amount": 600000,
                "decided": "2025-05-10",
                "disclosed": "2025-05-15",
                "reason": "施工现场安全措施不到位",
            },
            {
                "id": "X2",
                "reference": "浙罚字〔2025〕083号",
                "subject": "A",
                "amount": None,
                "decided": "2025-08-10",
                "disclosed": "2025-08-15",
                "reason": "扬尘治理不达标",
            },
        ],
        "expect": {"A": {"count": 2, "known": 600000, "unknown": 1, "signal": True}},
    },
}


def _doc_for(case_id, spec, decision):
    names = spec["companies"]
    subject = decision["subject"]
    label = names[subject] if isinstance(subject, str) else "、".join(names[code] for code in subject)
    common = {
        "reference": decision["reference"],
        "subject": label,
        "reason": decision["reason"],
        "decided": decision["decided"],
        "disclosed": decision["disclosed"],
    }
    if decision["amount"] is None:
        return NO_AMOUNT_TEMPLATE.format(**common)
    return TEMPLATE.format(amount=f"{decision['amount']:,}", **common)


def build(case_id, spec):
    folder = ROOT / case_id
    docs = folder / "docs"
    docs.mkdir(parents=True, exist_ok=True)

    facts = []
    for decision in spec["decisions"]:
        name = f"{decision['id']}.md"
        (docs / name).write_text(_doc_for(case_id, spec, decision), encoding="utf-8")
        facts.append(
            {
                "id": decision["id"],
                "reference": decision["reference"],
                "subject": decision["subject"],
                "amount": decision["amount"],
                "decided_on": decision["decided"],
                "disclosed_on": decision["disclosed"],
                "reason": decision["reason"],
                "source": f"docs/{name}",
                "evidence": "第 4 行金额" if decision["amount"] is not None else "第 4 行未披露",
                "reprint": decision.get("reprint", False),
            }
        )

    companies = {
        code: {"name": name, "role": "本体"}
        for code, name in spec["companies"].items()
    }
    payload = {"case": case_id, "note": spec["note"], "companies": companies, "facts": facts}
    (folder / "facts.json").write_text(
        json.dumps(payload, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    expected = {
        "case": case_id,
        "note": spec["note"],
        "period": spec.get("period"),
        "expect": spec["expect"],
    }
    (folder / "expected.json").write_text(
        json.dumps(expected, ensure_ascii=False, indent=2) + "\n", encoding="utf-8"
    )
    return len(facts)


def main():
    total = 0
    for case_id, spec in CASES.items():
        count = build(case_id, spec)
        total += count
        print(f"  {case_id}: {count} 条事实")
    print(f"\n生成 {len(CASES)} 组，共 {total} 条事实")


if __name__ == "__main__":
    main()
