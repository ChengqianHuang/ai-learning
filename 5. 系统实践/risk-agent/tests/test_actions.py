import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from core.runtime import Runtime

DATA = BASE / "data/cninfo/2025/graph.ttl"
TARGET = "http://example.org/risk#node_C09"


@unittest.skipUnless(DATA.is_file(), "未生成真实数据集")
class ActionFlowTest(unittest.TestCase):
    def setUp(self):
        self.runtime = Runtime([DATA])
        self.actions = self.runtime.actions

    def test_low_risk_executes_directly(self):
        result = self.actions.execute("标记风险", TARGET, "规则已判定", "analyst", False)
        self.assertEqual(result["result"], "approved")
        self.assertEqual(self.actions.pending(), [])

    def test_needs_confirmation_returns_ticket(self):
        result = self.actions.execute("发起核查", TARGET, "核实担保", "reviewer", False)
        self.assertEqual(result["result"], "pending")
        self.assertIn("ticket", result)
        self.assertEqual(len(self.actions.pending()), 1)

    def test_role_denied_before_ticket(self):
        result = self.actions.execute("通知责任人", TARGET, "上报", "analyst", False)
        self.assertFalse(result["ok"])
        self.assertEqual(result["result"], "denied")

    def test_approve_moves_to_approved(self):
        ticket = self.actions.execute("发起核查", TARGET, "核实", "reviewer", False)["ticket"]
        self.assertTrue(self.actions.approve(ticket, "reviewer", "同意")["ok"])
        status = self.actions.status(ticket)
        self.assertEqual(status["status"], "approved")
        self.assertEqual(status["approver"], "reviewer")
        self.assertEqual(self.actions.pending(), [], "批准后不该还在队列里")

    def test_reject_moves_to_denied(self):
        ticket = self.actions.execute("发起核查", TARGET, "核实", "reviewer", False)["ticket"]
        self.assertTrue(self.actions.reject(ticket, "reviewer", "证据不足")["ok"])
        self.assertEqual(self.actions.status(ticket)["status"], "denied")

    def test_cannot_decide_twice(self):
        ticket = self.actions.execute("发起核查", TARGET, "核实", "reviewer", False)["ticket"]
        self.actions.approve(ticket, "reviewer")
        again = self.actions.reject(ticket, "reviewer")
        self.assertFalse(again["ok"])
        self.assertIn("不能重复处理", again["error"])

    def test_unknown_ticket(self):
        self.assertIsNone(self.actions.status("http://example.org/risk#动作_不存在"))
        self.assertFalse(self.actions.approve("http://example.org/risk#动作_不存在", "reviewer")["ok"])

    def test_pending_carries_target_name(self):
        self.actions.execute("发起核查", TARGET, "核实", "reviewer", False)
        item = self.actions.pending()[0]
        self.assertEqual(item["target_name"], "中国建筑股份有限公司")


if __name__ == "__main__":
    unittest.main()
