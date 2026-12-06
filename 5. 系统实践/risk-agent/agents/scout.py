"""本体侦察：从年报正文里找本体还没覆盖的高频概念。

离线版：jieba 分词 → 统计跨块词频 → 减去本体词汇和年报通用词 → 领域词根加权。

为什么要做这一步：本体是手工写的，覆盖范围取决于写的人想到什么。年报里反复出现
而本体没有的概念，就是下一次扩展的候选。这一层只产出候选和证据位置，判断权仍然在人。
"""
from __future__ import annotations

import json
import re
from collections import defaultdict
from datetime import date
from pathlib import Path

import jieba.posseg as pseg

from core.ontology import load_tbox

BASE = Path(__file__).resolve().parents[1]
CHUNKS = BASE / "data" / "cninfo" / "chunks.jsonl"
OUTPUT = BASE / "data" / "scout" / "candidates.json"

# 年报里到处都有、但对风险建模没有区分度的词。
STOPWORDS = {
    "公司", "报告", "年度", "本期", "上年", "去年", "今年", "余额", "金额", "合计",
    "期末", "期初", "单位", "项目", "情况", "相关", "进行", "以及", "有限", "股份",
    "集团", "控股", "子公司", "本公司", "中国", "人民币", "万元", "亿元", "千元",
    "合并", "报表", "披露", "公告", "股东", "董事", "监事", "高级管理人员", "员工",
    "经营", "业务", "管理", "发展", "建设", "服务", "生产", "销售", "收入", "成本",
    "利润", "费用", "资产", "负债", "权益", "现金流", "财务", "会计", "审计",
    "指标", "数据", "分析", "变化", "变动", "增加", "减少", "变动原因", "主要",
    "注册资本", "注册地址", "办公地址", "股票", "代码", "简称", "上市",
    "其他", "上述", "其中", "如下", "以上", "适用", "不适用", "全文", "年度报告",
    "财务报表", "有限公司", "报告期", "报告期末", "有关", "相应", "分别",
    "是否", "能否", "本次", "持续", "进一步", "同时", "此外", "因此",
}

# jieba 词性：n 名词 / nz 专名 / nt 机构 / vn 名动词 / an 名形词
NOUN_FLAGS = {"n", "nz", "nt", "nr", "vn", "an"}

# 出现这些词根的概念，通常和风险建模直接相关，加权排前。
DOMAIN_ROOTS = {
    "风险": 3.0, "减值": 2.5, "受限": 3.0, "质押": 2.5, "担保": 2.5,
    "诉讼": 3.0, "仲裁": 2.5, "执行": 2.0, "违约": 3.0, "逾期": 3.0,
    "处罚": 3.0, "监管": 2.0, "关联": 2.5, "坏账": 2.5, "商誉": 2.5,
    "募集": 2.0, "补贴": 1.5, "诉讼": 2.5, "内控": 2.0, "审计": 1.5,
}

MIN_BLOCKS = 4        # 至少 4 个不同块出现过，过滤一次性表述
MIN_LEN, MAX_LEN = 2, 8


def known_terms(graph):
    """本体词汇 + 实例名称。实例名称也要拆开排除，否则「比亚迪」「宁德」会当成候选。"""
    from rdflib import RDFS

    from core.ontology import RISK

    vocab = set()
    for subject in graph.subjects(RDFS.label, None):
        label = graph.value(subject, RDFS.label)
        if label is not None:
            vocab.add(str(label))
        vocab.add(str(subject).rsplit("#", 1)[-1])
    names = [str(value) for value in graph.objects(None, RISK["名称"])]
    vocab.update(names)
    for name in names:
        for pair in pseg.cut(name):
            if len(pair.word) >= 2:
                vocab.add(pair.word)
    return vocab


def _weight(term):
    return max((w for root, w in DOMAIN_ROOTS.items() if root in term), default=1.0)


def scan(chunks, vocab):
    stats = defaultdict(lambda: {"blocks": 0, "pages": set(), "docs": set(), "sample": ""})
    for chunk in chunks:
        seen_in_block = set()
        for pair in pseg.cut(chunk["text"]):
            if pair.flag not in NOUN_FLAGS:
                continue
            term = pair.word.strip()
            if not (MIN_LEN <= len(term) <= MAX_LEN):
                continue
            if term in STOPWORDS or term in vocab or term.isdigit():
                continue
            if re.fullmatch(r"[a-zA-Z0-9%．.，,：:；;]+", term):
                continue
            if term in seen_in_block:
                continue
            seen_in_block.add(term)
            entry = stats[term]
            entry["blocks"] += 1
            entry["pages"].add(chunk["page"])
            entry["docs"].add(chunk["doc_id"])
            if not entry["sample"]:
                index = chunk["text"].find(term)
                start = max(0, index - 30)
                entry["sample"] = chunk["text"][start:start + 90].replace("\n", " ")

    candidates = []
    for term, entry in stats.items():
        if entry["blocks"] < MIN_BLOCKS:
            continue
        candidates.append(
            {
                "term": term,
                "blocks": entry["blocks"],
                "docs": sorted(entry["docs"]),
                "pages": sorted(entry["pages"])[:6],
                "weight": round(_weight(term), 2),
                "sample": entry["sample"],
            }
        )
    # 词频会偏向「投资」「新能源」这类通用词，本体缺口恰恰是低频但领域特定的。
    # 所以权重优先，再看跨文档覆盖，最后才看出现次数。
    candidates.sort(key=lambda item: (-item["weight"], -len(item["docs"]), -item["blocks"]))
    return candidates


GROUPS = (
    ("风险类", ("风险",), "风险类型、风险管理机制，本体目前只有 :事件，没有风险分类"),
    ("担保类", ("担保",), "担保物、反担保、担保额度，本体只有 :担保 一个类，粒度不够"),
    ("财务质量", ("坏账", "商誉", "减值", "受限"), "减值准备、账面价值，本体只有总量指标"),
    ("关联类", ("关联",), "关联方身份与关联交易类型，本体只有「关联方参与交易」一条规则"),
    ("治理类", ("治理", "内控", "审计"), "内控与审计意见，本体没有覆盖"),
)


def _group(term):
    for name, roots, hint in GROUPS:
        if any(root in term for root in roots):
            return name, hint
    return "其它", ""


def to_markdown(result):
    buckets = defaultdict(list)
    hints = {}
    for item in result["candidates"]:
        name, hint = _group(item["term"])
        buckets[name].append(item)
        hints[name] = hint

    lines = [
        "# 本体侦察报告",
        "",
        f"- 生成时间：{result['generated']}",
        f"- 语料：{len(result['documents'])} 份年报 {result['chunks']} 块",
        f"- 已在本体中的词汇：{result['known_vocabulary']} 个",
        "",
        "候选按领域权重排序，不按词频。「投资」出现 349 次但不是缺口，「反担保」12 次才是。",
        "",
    ]
    for name, _, _ in GROUPS + (("其它", (), ""),):
        items = buckets.get(name)
        if not items:
            continue
        lines += [f"## {name}", ""]
        if hints.get(name):
            lines += [f"> {hints[name]}", ""]
        lines += ["| 概念 | 出现 | 文档 | 首次页 | 上下文 |", "|---|---|---|---|---|"]
        for item in items:
            pages = "、".join(str(page) for page in item["pages"][:3])
            sample = item["sample"][:60].replace("|", "／")
            lines.append(
                f"| {item['term']} | {item['blocks']} | {len(item['docs'])} | {pages} | {sample} |"
            )
        lines.append("")
    return "\n".join(lines)


def run(top_n=30):
    chunks = [
        json.loads(line)
        for line in CHUNKS.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]
    graph = load_tbox()
    graph.parse(BASE / "data/cninfo/2025/graph.ttl", format="turtle")
    vocab = known_terms(graph)
    candidates = scan(chunks, vocab)
    result = {
        "generated": date.today().isoformat(),
        "chunks": len(chunks),
        "documents": sorted({chunk["doc_id"] for chunk in chunks}),
        "known_vocabulary": len(vocab),
        "candidates": candidates[:top_n],
    }
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    OUTPUT.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    (OUTPUT.parent / "report.md").write_text(to_markdown(result), encoding="utf-8")
    return result


def main():
    result = run()
    print(f"{len(result['documents'])} 份文档 {result['chunks']} 块，本体词汇 {result['known_vocabulary']} 个")
    markdown = to_markdown(result)
    print(markdown[:1200])


if __name__ == "__main__":
    main()
