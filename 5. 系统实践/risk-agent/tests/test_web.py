"""联网搜索工具：结果清洗、注册、证据结构。不联网，搜索函数用桩代替。"""
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

import sources.web as web
from core.tools import TOOLS, call_tool


class WebSearchTest(unittest.TestCase):
    def test_clean_hits_filters_internal_and_dedupes(self):
        raw = [
            {"title": "华为公告", "real_url": "https://example.com/a", "snippet": "x"},
            {"title": "AI 问答", "href": "https://ai.so.com/search?x", "snippet": "x"},
            {"title": "重复", "real_url": "https://example.com/a", "snippet": "y"},
            {"title": "空", "real_url": "", "snippet": ""},
            {"title": "二号", "href": "https://finance.example.org/b", "snippet": "内容"},
        ]
        hits = web.clean_hits(raw, 6)
        self.assertEqual(
            [h["url"] for h in hits],
            ["https://example.com/a", "https://finance.example.org/b"],
        )
        self.assertEqual(hits[0]["site"], "example.com")

    def test_tool_is_registered(self):
        names = [tool["name"] for tool in TOOLS]
        self.assertIn("web_search", names)

    def test_tool_attaches_evidence(self):
        original = web.search_web
        web.search_web = lambda query, count=6: [
            {
                "title": "某处罚新闻",
                "url": "https://example.com/news",
                "site": "example.com",
                "snippet": "被罚 60 万元",
            }
        ]
        try:
            out = call_tool(None, "web_search", {"query": "测试公司 行政处罚", "count": 3})
        finally:
            web.search_web = original
        self.assertTrue(out["ok"])
        hit = out["data"]["hits"][0]
        self.assertEqual(hit["evidence"][0]["position"], "https://example.com/news")
        self.assertIn("网页搜索", hit["evidence"][0]["title"])
        self.assertEqual(out["data"]["engine"], "so360")

    def test_empty_query_rejected_by_schema(self):
        out = call_tool(None, "web_search", {"query": "x"})
        self.assertFalse(out["ok"])
        self.assertIn("长度超出范围", out["error"])


if __name__ == "__main__":
    unittest.main()
