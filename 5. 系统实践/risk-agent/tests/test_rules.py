import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from core.graph_rdf import GraphStore
from rules import RULES
from rules.engine import collect, run

DATA = BASE / "data/cninfo/2025/graph.ttl"


@unittest.skipUnless(DATA.is_file(), "未生成真实数据集")
class RuleTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = GraphStore([DATA])
        cls.signals = run(cls.store.graph, RULES)

    def test_all_rules_produce_signals(self):
        rules_hit = {signal.rule for signal in self.signals}
        self.assertIn("cash.missing_amount", rules_hit)
        self.assertIn("cash.unpaid_ratio", rules_hit)

    def test_missing_amount_flags_c09(self):
        hits = [
            signal
            for signal in self.signals
            if signal.entity.endswith("node_C09") and signal.kind == "凭证信息缺失"
        ]
        self.assertTrue(hits)
        self.assertTrue(all(signal.refs for signal in hits), "信号必须带依据")

    def test_unpaid_ratio_has_amounts(self):
        hits = [s for s in self.signals if s.rule == "cash.unpaid_ratio"]
        self.assertTrue(hits)
        for signal in hits:
            self.assertIn("占已交付金额", signal.message)
            self.assertEqual(len(signal.refs), 2)

    def test_rerun_is_idempotent(self):
        before = len(collect(self.store.graph))
        again = run(self.store.graph, RULES)
        after = len(collect(self.store.graph))
        self.assertEqual(len(again), len(self.signals))
        self.assertEqual(before, after)


if __name__ == "__main__":
    unittest.main()
