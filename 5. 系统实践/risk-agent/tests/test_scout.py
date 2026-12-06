import json
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

CANDIDATES = BASE / "data" / "scout" / "candidates.json"


@unittest.skipUnless(CANDIDATES.is_file(), "未运行本体侦察")
class ScoutTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.result = json.loads(CANDIDATES.read_text(encoding="utf-8"))
        cls.terms = {item["term"] for item in cls.result["candidates"]}

    def test_has_candidates(self):
        self.assertGreater(len(self.result["candidates"]), 5)

    def test_finds_domain_gaps(self):
        # 这几个词在年报里反复出现，本体确实没有对应类或属性
        for term in ("反担保", "信用风险", "坏账", "商誉"):
            self.assertIn(term, self.terms, f"{term} 未被发现")

    def test_filters_noise(self):
        for term in ("有限公司", "年度报告", "适用", "财务报表"):
            self.assertNotIn(term, self.terms, f"{term} 属于噪音，应被过滤")

    def test_candidates_have_evidence(self):
        for item in self.result["candidates"]:
            self.assertTrue(item["pages"], f"{item['term']} 缺页码")
            self.assertTrue(item["sample"], f"{item['term']} 缺上下文")


if __name__ == "__main__":
    unittest.main()
