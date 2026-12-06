import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

VECTORS = BASE / "data/cninfo/vectors.npy"


@unittest.skipUnless(VECTORS.is_file(), "未构建向量索引")
class RetrievalTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from retrieval.index import Retriever

        cls.retriever = Retriever()

    def test_guarantee_query_hits_annual_report(self):
        hits = self.retriever.search("对外担保余额", top_k=3, doc_id="601668_2025")
        self.assertTrue(hits)
        self.assertIn("担保", hits[0]["text"])
        self.assertGreater(hits[0]["page"], 1)

    def test_doc_filter_isolation(self):
        hits = self.retriever.search("关联交易", top_k=3, doc_id="300750_2025")
        self.assertTrue(all(hit["doc_id"] == "300750_2025" for hit in hits))

    def test_scores_descending(self):
        hits = self.retriever.search("重大诉讼", top_k=4)
        scores = [hit["score"] for hit in hits]
        self.assertEqual(scores, sorted(scores, reverse=True))


if __name__ == "__main__":
    unittest.main()
