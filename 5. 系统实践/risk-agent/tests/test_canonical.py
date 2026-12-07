"""同文号归一的行为。

用构造数据验，因为真实数据集里恰好没有重复文号的事件——
没有反例，逻辑对错看不出来。
"""
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from rdflib import Literal, Namespace, RDF, XSD, URIRef  # noqa: E402

from core.canonical import merge_by_reference  # noqa: E402
from core.ontology import load_tbox  # noqa: E402

RISK = Namespace("http://example.org/risk#")
REF = "金罚决字〔2025〕001号"


def _graph():
    return load_tbox()


def _penalty(graph, ident, amount, disclosed, title="行政处罚决定书", reference=REF, extra=None):
    node = RISK[ident]
    graph.add((node, RDF.type, RISK["行政处罚"]))
    graph.add((node, RISK["公开文号"], Literal(reference)))
    graph.add((node, RISK["记录名称"], Literal(title)))
    graph.add((node, RISK["披露日期"], Literal(disclosed, datatype=XSD.date)))
    graph.add((node, RISK["涉案金额"], Literal(f"{amount:.2f}", datatype=XSD.decimal)))
    graph.add((node, RISK["涉及主体"], RISK["主体_测试"]))
    evidence = RISK[f"证据_{ident}"]
    graph.add((evidence, RDF.type, RISK["证据"]))
    graph.add((evidence, RISK["文档标题"], Literal(title)))
    graph.add((node, RISK["来源"], evidence))
    if extra:
        for key, value in extra.items():
            graph.add((node, RISK[key], value))
    return node


class CanonicalTest(unittest.TestCase):
    def test_reprint_merges_without_touching_amount(self):
        """转载：节点并掉，份数不增，金额保持原值，证据两条都留着。"""
        graph = _graph()
        _penalty(graph, "原件", 800_000, "2025-03-20")
        _penalty(graph, "转载", 800_000, "2025-03-21", title="监管处罚信息转载")
        merged = merge_by_reference(graph)
        self.assertEqual(merged, 1)
        left = list(graph.subjects(RDF.type, RISK["行政处罚"]))
        self.assertEqual(len(left), 1, "只应剩一个决定节点")
        self.assertAlmostEqual(float(graph.value(left[0], RISK["涉案金额"])), 800_000)
        self.assertEqual(len(list(graph.objects(left[0], RISK["来源"]))), 2, "转载的证据也要挂上")

    def test_correction_overrides_amount(self):
        """更正：金额替换而不是相加。"""
        graph = _graph()
        _penalty(graph, "原件", 800_000, "2025-03-20")
        _penalty(graph, "更正", 600_000, "2025-06-01", title="行政处罚决定书更正公告")
        merge_by_reference(graph)
        left = list(graph.subjects(RDF.type, RISK["行政处罚"]))
        self.assertEqual(len(left), 1)
        value = graph.value(left[0], RISK["涉案金额"])
        self.assertAlmostEqual(float(value), 600_000, msg="更正后应为 60 万，不是 80 万也不是 140 万")

    def test_different_references_kept_apart(self):
        """文号不同就是两份决定，不能合并。"""
        graph = _graph()
        _penalty(graph, "甲", 800_000, "2025-03-20", reference="金罚决字〔2025〕001号")
        _penalty(graph, "乙", 900_000, "2025-03-21", reference="金罚决字〔2025〕002号")
        merged = merge_by_reference(graph)
        self.assertEqual(merged, 0)
        self.assertEqual(len(list(graph.subjects(RDF.type, RISK["行政处罚"]))), 2)

    def test_voucher_with_reference_not_merged(self):
        """合同也带文号，但同一编号不代表同一份凭证，不能被并进事件。"""
        graph = _graph()
        _penalty(graph, "处罚", 800_000, "2025-03-20")
        voucher = RISK["合同_甲"]
        graph.add((voucher, RDF.type, RISK["合同"]))
        graph.add((voucher, RISK["公开文号"], Literal(REF)))
        merged = merge_by_reference(graph)
        self.assertEqual(merged, 0, "合同不该被合并")
        self.assertIn((voucher, RDF.type, RISK["合同"]), graph)

    def test_idempotent(self):
        """重复跑归一不该继续合并或丢证据。"""
        graph = _graph()
        _penalty(graph, "原件", 800_000, "2025-03-20")
        _penalty(graph, "转载", 800_000, "2025-03-21", title="监管处罚信息转载")
        first = merge_by_reference(graph)
        second = merge_by_reference(graph)
        self.assertEqual(first, 1)
        self.assertEqual(second, 0)


if __name__ == "__main__":
    unittest.main()
