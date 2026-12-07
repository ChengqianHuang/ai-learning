"""文档版本的行为。

关键约定：版本只由内容哈希决定。同一文件重复抓取不能产生新版本，
否则「更正」就没法和「重复抓取」区分开。
"""
import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from rdflib import Namespace  # noqa: E402

from core.documents import attach, digest_of, latest_of, register, versions_of  # noqa: E402
from core.ontology import load_tbox  # noqa: E402

RISK = Namespace("http://example.org/risk#")
URL = "https://example.org/penalty/a.pdf"


class DocumentTest(unittest.TestCase):
    def setUp(self):
        self.graph = load_tbox()

    def test_first_fetch_creates_version_one(self):
        node, created = register(self.graph, URL, digest_of("v1"), "2025-03-20T10:00:00")
        self.assertTrue(created)
        self.assertEqual(int(self.graph.value(node, RISK["版本号"])), 1)

    def test_same_content_does_not_create_version(self):
        """重复抓取同一份文件不该产生版本 2。"""
        first, _ = register(self.graph, URL, digest_of("v1"), "2025-03-20T10:00:00")
        again, created = register(self.graph, URL, digest_of("v1"), "2025-03-25T08:00:00")
        self.assertFalse(created)
        self.assertEqual(first, again)
        self.assertEqual(len(versions_of(self.graph, URL)), 1)

    def test_changed_content_creates_new_version(self):
        """内容变了才是新版本，且链回上一版。"""
        first, _ = register(self.graph, URL, digest_of("v1"), "2025-03-20T10:00:00")
        second, created = register(self.graph, URL, digest_of("v2"), "2025-06-01T09:00:00")
        self.assertTrue(created)
        self.assertEqual(int(self.graph.value(second, RISK["版本号"])), 2)
        self.assertEqual(self.graph.value(second, RISK["前一版本"]), first)

    def test_old_version_kept(self):
        """更正之后旧版本必须还在，否则旧结论无法复现。"""
        first, _ = register(self.graph, URL, digest_of("v1"), "2025-03-20T10:00:00")
        register(self.graph, URL, digest_of("v2"), "2025-06-01T09:00:00")
        versions = versions_of(self.graph, URL)
        self.assertEqual(len(versions), 2)
        self.assertEqual(versions[0], first)
        self.assertEqual(str(self.graph.value(first, RISK["内容哈希"])), digest_of("v1"))

    def test_latest_points_to_newest(self):
        register(self.graph, URL, digest_of("v1"), "2025-03-20T10:00:00")
        latest, _ = register(self.graph, URL, digest_of("v2"), "2025-06-01T09:00:00")
        self.assertEqual(latest_of(self.graph, URL), latest)

    def test_different_url_independent(self):
        """不同地址各自从 1 开始，互不影响。"""
        node, _ = register(self.graph, "https://example.org/b.pdf", digest_of("x"), "2025-01-01T00:00:00")
        self.assertEqual(int(self.graph.value(node, RISK["版本号"])), 1)

    def test_evidence_points_to_version(self):
        """证据指向具体版本，不是指向 URL。"""
        first, _ = register(self.graph, URL, digest_of("v1"), "2025-03-20T10:00:00")
        evidence = RISK["证据_测试"]
        attach(self.graph, evidence, first)
        self.assertEqual(self.graph.value(evidence, RISK["引用文档"]), first)


if __name__ == "__main__":
    unittest.main()
