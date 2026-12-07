"""同文号归一：一份决定只留一个节点。

一份行政处罚决定常被多处披露——官网原件、媒体转载、后续更正公告。它们文号相同，
但在源数据里是不同的 @id。不归一的话，规则会把转载数成一次新处罚，把更正数成一次叠加。

归一只做三件事：
1. 同一文号留一个主节点（披露日最早的那条）
2. 转载的来源证据挂到主节点，份数不变
3. 更正的金额覆盖主节点的值，而不是相加

归并不猜测。判断「这是更正」靠两个显式信号：标题含「更正」，或有 :更正日期。
靠不住的一律当转载处理——证据留着，值不动。
"""
from __future__ import annotations

from collections import defaultdict

from rdflib import RDF

from core.graph_rdf import RISK

CORRECTION_WORDS = ("更正", "勘误", "补正")

# 只有事件类才按文号归一。合同、发票也有「文号」，但同一编号不代表同一份凭证，
# 把它们并进来会删掉凭证链，未付比例这类规则就没数据可算了。
EVENT_TYPES = (RISK["行政处罚"], RISK["诉讼"], RISK["执行案件"])


def _is_correction(graph, node):
    title = str(graph.value(node, RISK["文档标题"]) or "")
    name = str(graph.value(node, RISK["记录名称"]) or "")
    if any(word in title or word in name for word in CORRECTION_WORDS):
        return True
    return graph.value(node, RISK["更正日期"]) is not None


def _sort_key(graph, node):
    disclosed = graph.value(node, RISK["披露日期"])
    event = graph.value(node, RISK["事件日期"])
    return str(disclosed or event or "9999-12-31")


def merge_by_reference(graph):
    """返回合并掉的节点数。调用方应在映射完成后、写文件之前执行。"""
    groups = defaultdict(list)
    for record in graph.subjects(RISK["公开文号"], None):
        if not any((record, RDF.type, kind) in graph for kind in EVENT_TYPES):
            continue
        reference = str(graph.value(record, RISK["公开文号"]))
        if not reference:
            continue
        groups[reference].append(record)

    merged = 0
    for nodes in groups.values():
        if len(nodes) < 2:
            continue
        nodes.sort(key=lambda node: _sort_key(graph, node))
        primary = nodes[0]
        for extra in nodes[1:]:
            for evidence in graph.objects(extra, RISK["来源"]):
                graph.add((primary, RISK["来源"], evidence))
            for reason in graph.objects(extra, RISK["事由"]):
                graph.add((primary, RISK["事由"], reason))
            amount = graph.value(extra, RISK["涉案金额"])
            if amount is not None and _is_correction(graph, extra):
                # 更正替换旧值；graph.set 保证同一属性只剩一个值。
                graph.set((primary, RISK["涉案金额"], amount))
                for key in ("更正日期", "披露日期"):
                    value = graph.value(extra, RISK[key])
                    if value is not None:
                        graph.set((primary, RISK[key], value))
            graph.remove((extra, None, None))
            merged += 1
    return merged
