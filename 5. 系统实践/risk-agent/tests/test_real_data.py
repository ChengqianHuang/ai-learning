import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from pyshacl import validate
from rdflib import RDF, Namespace

from core.entity_resolution import EntityResolver
from core.graph_rdf import GraphStore
from core.ontology import load_shapes

RISK = Namespace("http://example.org/risk#")
DATA = BASE / "data/cninfo/2025/graph.ttl"


@unittest.skipUnless(DATA.is_file(), "未生成真实数据集，先跑 sources.jsonld")
class RealDataTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.store = GraphStore([DATA])
        cls.resolver = EntityResolver(cls.store.graph)

    def test_ten_listed_companies(self):
        count = len(list(self.store.graph.subjects(RDF.type, RISK["上市公司"])))
        self.assertEqual(count, 10)

    def test_resolve_by_credit_code_and_alias(self):
        by_code = self.resolver.resolve("91440300192317458F")
        self.assertEqual(by_code["candidates"][0]["score"], 1.0)

        by_alias = self.resolver.resolve("比亚迪")
        self.assertEqual(by_alias["candidates"][0]["match"], "别名")

    def test_byd_holders_have_evidence(self):
        profile = self.store.profile(f"{RISK}node_C01")
        self.assertEqual(len(profile["holders"]), 10)
        for holder in profile["holders"]:
            self.assertTrue(holder["evidence"], f"{holder['name']} 缺证据")

    def test_shapes_conform(self):
        conforms, _, text = validate(
            self.store.graph, shacl_graph=load_shapes(), inference="rdfs", allow_warnings=True
        )
        self.assertTrue(conforms, text[:600])


if __name__ == "__main__":
    unittest.main()
