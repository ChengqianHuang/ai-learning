"""提案 A–G 的验收用例。

大部分用构造的小图，口径问题不依赖真实数据也能验证；B 和 E 用真实图，
因为那两条验的是「同一份数据两个入口」，必须拿真的。
"""
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from rdflib import Literal, Namespace, RDF, XSD, URIRef  # noqa: E402
from pyshacl import validate  # noqa: E402

from core.events import events_of, penalty_summary  # noqa: E402
from core.ontology import load_shapes, load_tbox  # noqa: E402
from core.runtime import Runtime  # noqa: E402
from rules.exposure import RepeatOffense  # noqa: E402

RISK = Namespace("http://example.org/risk#")
COMPANY = RISK["主体_测试"]
BRANCH = RISK["主体_测试分行"]
REAL = BASE / "data/cninfo/2025/graph.ttl"


def _graph():
    graph = load_tbox()
    for node, name in ((COMPANY, "测试股份有限公司"), (BRANCH, "测试股份有限公司深圳分行")):
        graph.add((node, RDF.type, RISK["公司"]))
        graph.add((node, RISK["名称"], Literal(name)))
    return graph


def _evidence(graph, key="E1"):
    node = RISK[f"证据_{key}"]
    graph.add((node, RDF.type, RISK["证据"]))
    graph.add((node, RISK["文档标题"], Literal("测试处罚决定书")))
    graph.add((node, RISK["文档位置"], Literal("第 1 页")))
    graph.add((node, RISK["取得日期"], Literal("2026-12-07", datatype=XSD.date)))
    return node


def _penalty(graph, ident, amount=None, reasons=("事由",), decided=None, disclosed=None, subject=COMPANY):
    record = RISK[ident]
    graph.add((record, RDF.type, RISK["行政处罚"]))
    graph.add((record, RISK["涉及主体"], subject))
    graph.add((record, RISK["记录名称"], Literal(ident)))
    for reason in reasons:
        graph.add((record, RISK["事由"], Literal(reason)))
    if amount is not None:
        # 必须字符串构造：rdflib 用数值配 xsd:decimal 生成的字面量 SHACL 判不过。
        graph.add((record, RISK["涉案金额"], Literal(f"{amount:.2f}", datatype=XSD.decimal)))
    if decided:
        graph.add((record, RISK["决定日期"], Literal(decided, datatype=XSD.date)))
    if disclosed:
        graph.add((record, RISK["披露日期"], Literal(disclosed, datatype=XSD.date)))
    graph.add((record, RISK["来源"], _evidence(graph, ident)))
    return record


class PenaltyAcceptanceTest(unittest.TestCase):
    def test_a_multiple_reasons_count_once(self):
        """A：一份决定两个事由，计 1 份、金额只算一次，不触发重复受罚。"""
        graph = _graph()
        _penalty(graph, "决定A", amount=300_000, reasons=("虚开发票", "未按规定申报"))
        signals = RepeatOffense().evaluate(graph)
        self.assertEqual(signals, [], "只有 1 份决定，不该出频次信号")
        summary = penalty_summary(graph, str(COMPANY))
        self.assertEqual(summary["count"], 1)
        self.assertEqual(summary["known_total"], 300_000)

    def test_a_multiple_reasons_no_double_amount(self):
        """A 延伸：两条决定各有多个事由，金额不能按事由重复累加。"""
        graph = _graph()
        _penalty(graph, "决定A1", amount=300_000, reasons=("事由一", "事由二"), decided="2025-03-01")
        _penalty(graph, "决定A2", amount=200_000, reasons=("事由三", "事由四"), decided="2025-06-01")
        signals = RepeatOffense().evaluate(graph)
        self.assertEqual(len(signals), 1)
        self.assertIn("50 万元", signals[0].message, "总额应是 30+20，不是按事由翻倍")

    def test_c_disclosed_only_does_not_become_decided(self):
        """C：只有披露日的记录，按决定日查不到，也不该被当成决定日。"""
        graph = _graph()
        _penalty(graph, "决定C", amount=300_000, disclosed="2025-02-19")
        by_decided = penalty_summary(graph, str(COMPANY), {"start": "2025-01-01", "end": "2026-01-01"})
        by_disclosed = penalty_summary(
            graph, str(COMPANY), {"start": "2025-01-01", "end": "2026-01-01"}, basis="disclosed"
        )
        self.assertEqual(by_decided["count"], 0, "没有决定日就不该进决定口径")
        self.assertEqual(by_disclosed["count"], 1)

    def test_c_period_end_exclusive(self):
        """C：恰在结束日的决定归入下一期，含首不含尾。"""
        graph = _graph()
        _penalty(graph, "决定C2", amount=300_000, decided="2026-01-01")
        window = penalty_summary(graph, str(COMPANY), {"start": "2025-01-01", "end": "2026-01-01"})
        self.assertEqual(window["count"], 0, "结束日当天不算本期")

    def test_d_unknown_amount_reported_separately(self):
        """D：一份 30 万、一份金额未知，得到 2 份 + 已知 30 万 + 1 份未知。"""
        graph = _graph()
        _penalty(graph, "决定D1", amount=300_000, decided="2025-03-01")
        _penalty(graph, "决定D2", amount=None, decided="2025-05-01")
        signals = RepeatOffense().evaluate(graph)
        self.assertEqual(len(signals), 1)
        self.assertIn("2 份", signals[0].message)
        self.assertIn("30 万元", signals[0].message)
        self.assertIn("1 份金额未知", signals[0].message)

    def test_branch_counted_separately_from_head(self):
        """B 的内核：分行受罚不累加到总行自身。"""
        graph = _graph()
        _penalty(graph, "总行处罚", amount=600_000, decided="2025-02-19", subject=COMPANY)
        _penalty(graph, "分行处罚", amount=2_900_000, decided="2025-02-19", subject=BRANCH)
        graph.add((BRANCH, RISK["分支机构"], COMPANY))
        own = penalty_summary(graph, str(COMPANY))
        joined = penalty_summary(graph, str(COMPANY), include_related=True)
        self.assertEqual(own["count"], 1, "总行自身只有 1 份")
        self.assertEqual(joined["count"], 2, "关联清单应含分行")

    def test_f_shapes_reject_bad_values(self):
        """F：字符串金额、空白事由、字符串日期都是 Violation；只缺日期是 Warning。"""
        graph = _graph()
        record = RISK["决定F"]
        graph.add((record, RDF.type, RISK["行政处罚"]))
        graph.add((record, RISK["涉及主体"], COMPANY))
        graph.add((record, RISK["事由"], Literal("   ")))
        graph.add((record, RISK["涉案金额"], Literal("三十万元")))
        graph.add((record, RISK["事件日期"], Literal("2025年2月19日")))
        graph.add((record, RISK["来源"], _evidence(graph, "F")))
        conforms, _, text = validate(
            graph, shacl_graph=load_shapes(), inference="rdfs", allow_warnings=True
        )
        self.assertFalse(conforms, "非法金额/空白事由/字符串日期应判不合规")
        for keyword in ("涉案金额", "事由", "事件日期"):
            self.assertIn(keyword, text, f"{keyword} 的问题应出现在报告里")

    def test_f_missing_date_is_only_warning(self):
        """F：只缺日期时允许发布，另立警告。"""
        graph = _graph()
        _penalty(graph, "决定F2", amount=300_000)
        conforms, _, _ = validate(
            graph, shacl_graph=load_shapes(), inference="rdfs", allow_warnings=True
        )
        self.assertTrue(conforms, "缺日期是 Warning，不该阻断发布")


@unittest.skipUnless(REAL.is_file(), "未生成真实数据集")
class RealDataAcceptanceTest(unittest.TestCase):
    """B 和 E 用真实图：验的是两个入口对同一份数据给同一答案。"""

    @classmethod
    def setUpClass(cls):
        cls.runtime = Runtime([REAL])
        cls.cmb = "http://example.org/risk#node_C06"

    def test_b_disclosed_2025_scope(self):
        """B：招行关联范围在 2025 年披露的处罚，应为 2 份、350 万元。"""
        result = penalty_summary(
            self.runtime.graph,
            self.cmb,
            {"start": "2025-01-01", "end": "2026-01-01"},
            basis="disclosed",
            include_related=True,
        )
        self.assertEqual(result["count"], 2)
        self.assertEqual(result["known_total"], 3_500_000)

    def test_b_head_office_alone(self):
        """B：只查总行自身，1 份、60 万元——不再是「3 次 380 万」。"""
        result = penalty_summary(
            self.runtime.graph,
            self.cmb,
            {"start": "2025-01-01", "end": "2026-01-01"},
            basis="disclosed",
        )
        self.assertEqual(result["count"], 1)
        self.assertEqual(result["known_total"], 600_000)

    def test_e_report_and_agent_same_iris(self):
        """E：报告与 Agent 在同一主体、同一关联范围下给出相同的事件 IRI。"""
        from agents.report import _events

        report_ids = {item["id"] for item in _events(self.runtime.graph, self.cmb)}
        agent_ids = {item["id"] for item in events_of(self.runtime.graph, self.cmb, include_related=False)}
        self.assertEqual(report_ids, agent_ids)

    def test_e_undated_event_still_listed(self):
        """E：缺日期的事件照样出现在清单里，并标注日期未确证。"""
        items = events_of(self.runtime.graph, self.cmb, include_related=True)
        undated = [item for item in items if item["event_date"] is None]
        for item in undated:
            self.assertEqual(item["date_note"], "日期未确证")


if __name__ == "__main__":
    unittest.main()
