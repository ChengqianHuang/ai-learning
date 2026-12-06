import sys
import time
import unittest
from pathlib import Path
from unittest.mock import patch

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from agents.investigator import _call_with_retry, execute_many, run
from core.runtime import Runtime
from core.tools import TransientError

DATA = BASE / "data/cninfo/2025/graph.ttl"


def _calls(*names):
    return [
        {"type": "tool_use", "id": f"t{index}", "name": name, "input": {}}
        for index, name in enumerate(names, 1)
    ]


@unittest.skipUnless(DATA.is_file(), "未生成真实数据集")
class HarnessTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.runtime = Runtime([DATA])

    def test_retries_transient_failure(self):
        with patch("agents.investigator.call_tool") as fake:
            fake.side_effect = [
                TransientError("超时"),
                TransientError("超时"),
                {"ok": True, "data": []},
            ]
            outcome = _call_with_retry(self.runtime, "list_risk_signals", {})
        self.assertTrue(outcome["ok"])
        self.assertEqual(fake.call_count, 3, "两次重试后成功")

    def test_gives_up_after_retry_limit(self):
        with patch("agents.investigator.call_tool") as fake:
            fake.side_effect = TransientError("一直失败")
            outcome = _call_with_retry(self.runtime, "list_risk_signals", {})
        self.assertFalse(outcome["ok"])
        self.assertEqual(fake.call_count, 3, "初试加两次重试，不再多")

    def test_business_error_not_retried(self):
        with patch("agents.investigator.call_tool") as fake:
            fake.return_value = {"ok": False, "error": "实体不存在"}
            outcome = _call_with_retry(self.runtime, "entity_profile", {})
        self.assertFalse(outcome["ok"])
        self.assertEqual(fake.call_count, 1, "业务错误不该重试")

    def test_tools_run_in_parallel(self):
        def slow(*_args, **_kwargs):
            time.sleep(0.25)
            return {"ok": True, "data": []}

        with patch("agents.investigator.call_tool", side_effect=slow):
            start = time.perf_counter()
            execute_many(_calls("entity_profile", "list_risk_signals"), self.runtime, {})
            elapsed = time.perf_counter() - start
        self.assertLess(elapsed, 0.45, f"两个 0.25s 的工具串行要 0.5s，实际 {elapsed:.2f}s")

    def test_token_budget_stops_run(self):
        def greedy(_messages):
            return {
                "content": [{"type": "text", "text": "结论 [E1]"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 200_000, "output_tokens": 1},
            }

        evidence = {"E1": {"title": "t", "position": "1", "date": "d"}}
        with self.assertRaises(RuntimeError) as caught:
            run("问题", greedy, self.runtime, evidence, 3)
        self.assertIn("token 预算", str(caught.exception))

    def test_tool_failure_prompts_correction(self):
        """工具报错后要追加一条修正提示，并把 hint 送到模型手里。"""
        seen = []

        def reply(messages):
            seen.append(messages)
            if len(seen) == 1:
                return {
                    "content": [
                        {
                            "type": "tool_use",
                            "id": "t1",
                            "name": "entity_profile",
                            "input": {"entity_id": "node_C99"},
                        }
                    ],
                    "stop_reason": "tool_use",
                    "usage": {"input_tokens": 10, "output_tokens": 5},
                }
            return {
                "content": [{"type": "text", "text": "结论 [E1]"}],
                "stop_reason": "end_turn",
                "usage": {"input_tokens": 10, "output_tokens": 5},
            }

        evidence = {"E1": {"title": "t", "position": "1", "date": "d"}}
        run("问题", reply, self.runtime, evidence, 4)

        second = seen[1]
        tool_result = second[-1]["content"][0]
        self.assertIn("hint", tool_result["content"], "错误返回里要带 hint")
        hint = second[-1]["content"][-1]
        self.assertIn("工具失败", hint["text"], "追加的提示要说明是工具失败")


if __name__ == "__main__":
    unittest.main()
