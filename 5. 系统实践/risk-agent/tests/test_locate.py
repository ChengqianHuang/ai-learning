"""原文定位的行为。

片段必须从文件里读出来。能由调用方随便传的「定位」，等于没有定位。
"""
import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from rdflib import Namespace  # noqa: E402

from core.locate import locate_line, resolve, verify  # noqa: E402
from core.ontology import load_tbox  # noqa: E402

RISK = Namespace("http://example.org/risk#")
EVIDENCE = RISK["证据_测试"]


class LocateTest(unittest.TestCase):
    def setUp(self):
        self.graph = load_tbox()
        self.tmp = tempfile.TemporaryDirectory()
        self.path = Path(self.tmp.name) / "doc.md"
        self.path.write_text("# 决定书\n\n罚款金额人民币捌拾万元整。\n决定日期：2025-03-15\n", encoding="utf-8")

    def tearDown(self):
        self.tmp.cleanup()

    def test_reads_snippet_from_file(self):
        """片段是读出来的，不是传进来的。"""
        locate_line(self.graph, EVIDENCE, self.path, 3)
        located = resolve(self.graph, EVIDENCE)
        self.assertEqual(located["snippet"], "罚款金额人民币捌拾万元整。")
        self.assertEqual(located["line"], 3)

    def test_empty_line_rejected(self):
        with self.assertRaises(ValueError):
            locate_line(self.graph, EVIDENCE, self.path, 2)

    def test_out_of_range_rejected(self):
        with self.assertRaises(IndexError):
            locate_line(self.graph, EVIDENCE, self.path, 99)

    def test_verify_detects_changed_text(self):
        """原文被改过，核对必须对不上。"""
        locate_line(self.graph, EVIDENCE, self.path, 3)
        self.assertTrue(verify(self.graph, EVIDENCE, self.path)["ok"])
        self.path.write_text("# 决定书\n\n罚款金额人民币陆拾万元整。\n", encoding="utf-8")
        result = verify(self.graph, EVIDENCE, self.path)
        self.assertFalse(result["ok"])
        self.assertEqual(result["reason"], "原文该行已变化")

    def test_resolve_without_location(self):
        self.assertIsNone(resolve(self.graph, RISK["证据_没定位"]))

    def test_relocate_overwrites(self):
        """重复定位覆盖旧坐标，不新增第二个定位节点。"""
        locate_line(self.graph, EVIDENCE, self.path, 3)
        first = self.graph.value(EVIDENCE, RISK["证据定位"])
        locate_line(self.graph, EVIDENCE, self.path, 3)
        self.assertEqual(self.graph.value(EVIDENCE, RISK["证据定位"]), first)
        self.assertEqual(len(list(self.graph.objects(EVIDENCE, RISK["证据定位"]))), 1)


if __name__ == "__main__":
    unittest.main()
