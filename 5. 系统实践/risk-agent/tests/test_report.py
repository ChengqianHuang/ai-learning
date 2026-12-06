import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from agents.report import build
from core.ontology import RISK
from core.runtime import Runtime

DATA = BASE / "data/cninfo/2025/graph.ttl"


@unittest.skipUnless(DATA.is_file(), "未生成真实数据集")
class ReportTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = Runtime([DATA])

    def test_report_has_sections(self):
        result = build(self.runtime, str(RISK["node_C09"]))
        text = result["markdown"]
        for section in ("结论", "风险信号", "关联方交易", "诉讼", "交易凭证一致性", "证据清单"):
            self.assertIn(section, text)

    def test_report_cites_evidence(self):
        result = build(self.runtime, str(RISK["node_C01"]))
        self.assertIn("[E1]", result["markdown"])
        self.assertGreater(result["stats"]["evidence"], 0)

    def test_related_parties_aggregated(self):
        result = build(self.runtime, str(RISK["node_C09"]))
        text = result["markdown"]
        # 中建三局涉及 5 条凭证，报告里只应聚合为表格中的一行
        self.assertEqual(text.count("| 中建三局集团有限公司 |"), 1)
        self.assertIn("| 5 条 |", text)
        self.assertIn("关联方 4 家", text)

    def test_missing_entity_raises(self):
        with self.assertRaises(ValueError):
            build(self.runtime, str(RISK["node_不存在"]))


if __name__ == "__main__":
    unittest.main()
