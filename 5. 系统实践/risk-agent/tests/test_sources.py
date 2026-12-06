import sys
import tempfile
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from sources.base import Chunk, RawDocument, SourceAdapter
from sources.local import LocalFileSource


class SourceContractTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        root = Path(self.tmp.name)
        (root / "公告.txt").write_text("第一段内容\n\n第二段内容", encoding="utf-8")
        self.source = LocalFileSource(root)

    def tearDown(self):
        self.tmp.cleanup()

    def test_adapter_conforms_to_protocol(self):
        self.assertIsInstance(self.source, SourceAdapter)

    def test_list_documents_returns_raw_documents(self):
        documents = self.source.list_documents("91440300MA5F1234X1")
        self.assertEqual(len(documents), 1)
        document = documents[0]
        self.assertIsInstance(document, RawDocument)
        self.assertEqual(document.media_type, "text/plain")

    def test_parse_returns_chunks_with_location(self):
        document = self.source.list_documents("91440300MA5F1234X1")[0]
        chunks = self.source.parse(document)
        self.assertEqual(len(chunks), 2)
        self.assertIsInstance(chunks[0], Chunk)
        self.assertEqual(chunks[0].location, "第 1 段")


if __name__ == "__main__":
    unittest.main()
