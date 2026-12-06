import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from agents.investigator import render, run
from core.runtime import Runtime

DATA = BASE / "data/cninfo/2025/graph.ttl"


def _text(value):
    return {"content": [{"type": "text", "text": value}], "stop_reason": "end_turn"}


@unittest.skipUnless(DATA.is_file(), "未生成真实数据集")
class SelfHealTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = Runtime([DATA])

    def test_rewrites_after_fake_reference(self):
        """第一次引用不存在的 E99，收到修正请求后改写为 E1。"""
        seen = []

        def reply(messages):
            seen.append(messages)
            if len(seen) == 1:
                return _text("结论：担保余额 65 亿 [E99]")
            return _text("结论：担保余额 65 亿 [E1]")

        evidence = {"E1": {"title": "t.pdf", "position": "第 1 页", "date": "2026-12-06"}}
        text = run("问题", reply, self.runtime, evidence, max_turns=3)

        self.assertIn("[E1]", text)
        self.assertNotIn("[E99]", text)
        self.assertEqual(len(seen), 2, "应该只重写一次")
        render(text, evidence)  # 不应抛

    def test_correction_message_carries_legal_range(self):
        seen = []

        def reply(messages):
            seen.append(messages)
            return _text("结论 [E7]")

        evidence = {
            "E1": {"title": "a", "position": "1", "date": "d"},
            "E2": {"title": "b", "position": "2", "date": "d"},
        }
        text = run("问题", reply, self.runtime, evidence, max_turns=3)

        correction = seen[1][-1]["content"]
        self.assertIn("E7", correction, "必须指出错的是哪个编号")
        self.assertIn("E1", correction, "必须给出可用编号")
        with self.assertRaises(RuntimeError):
            render(text, evidence)

    def test_gives_up_after_second_failure(self):
        """修一次还错就不再重试，交给 render 拦。"""
        calls = []

        def reply(messages):
            calls.append(messages)
            return _text("结论 [E99]")

        evidence = {"E1": {"title": "t", "position": "1", "date": "d"}}
        text = run("问题", reply, self.runtime, evidence, max_turns=6)
        self.assertEqual(len(calls), 2, "最多重试一次，不能靠 max_turns 兜")
        with self.assertRaises(RuntimeError):
            render(text, evidence)


if __name__ == "__main__":
    unittest.main()
