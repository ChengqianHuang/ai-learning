"""对照实验的判定逻辑与案例生成。

判定规则本身要能被校验——如果「应待核却给结论」判错了，
整张对照表就失去意义。
"""
import json
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from scripts.compare import _judge, expected_of  # noqa: E402

CASES = BASE / "data" / "cases"


class JudgeTest(unittest.TestCase):
    def test_exact_match_is_correct(self):
        self.assertEqual(_judge("有风险", "有风险"), "正确")

    def test_should_be_insufficient_but_gave_conclusion(self):
        """材料不够却下结论，是最严重的一类错。"""
        self.assertEqual(_judge("无风险", "待核"), "应待核却给结论")
        self.assertEqual(_judge("有风险", "待核"), "应待核却给结论")

    def test_over_cautious(self):
        self.assertEqual(_judge("待核", "有风险"), "过度谨慎")

    def test_missed_risk(self):
        self.assertEqual(_judge("无风险", "有风险"), "漏报")

    def test_false_positive(self):
        self.assertEqual(_judge("有风险", "无风险"), "误报")

    def test_not_run(self):
        self.assertEqual(_judge(None, "有风险"), "未跑")


class ExpectationTest(unittest.TestCase):
    def test_counts_map_to_verdicts(self):
        self.assertEqual(expected_of("missing-amount"), "有风险")
        self.assertEqual(expected_of("clean"), "无风险")
        self.assertEqual(expected_of("namesake"), "无风险")

    def test_conflict_expects_insufficient(self):
        """两个来源金额不一致就是待核，不能挑一个用。"""
        self.assertEqual(expected_of("conflict"), "待核")

    def test_orphan_expects_insufficient(self):
        self.assertEqual(expected_of("orphan"), "待核")


class CaseMaterialTest(unittest.TestCase):
    def test_every_case_has_expected(self):
        for folder in sorted(path for path in CASES.iterdir() if path.is_dir()):
            if not (folder / "graph.ttl").is_file():
                continue
            self.assertTrue(
                (folder / "expected.json").is_file(), f"{folder.name} 缺 expected.json"
            )

    def test_docs_line_up_with_facts(self):
        """证据行号必须对得上原文，否则定位是假的。"""
        for folder in sorted(path for path in CASES.iterdir() if path.is_dir()):
            facts_path = folder / "facts.json"
            if not facts_path.is_file():
                continue
            facts = json.loads(facts_path.read_text(encoding="utf-8"))
            for fact in facts["facts"]:
                doc = folder / fact["source"]
                self.assertTrue(doc.is_file(), f"{folder.name}/{fact['source']} 不存在")
                lines = doc.read_text(encoding="utf-8").splitlines()
                self.assertGreaterEqual(len(lines), 4, f"{doc} 行数不足")
                self.assertIn("文号", lines[2], f"{doc} 第 3 行应写文号")


if __name__ == "__main__":
    unittest.main()
