import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from pyshacl import validate
from rdflib import RDF, Graph, Namespace

from core.graph_rdf import GraphStore
from core.ontology import load_shapes, load_tbox
from domains import DOMAINS

RISK = Namespace("http://example.org/risk#")


class OntologyTest(unittest.TestCase):
    def test_every_domain_has_ontology(self):
        for name in DOMAINS:
            self.assertTrue(
                (BASE / "domains" / name / "ontology.ttl").is_file(),
                f"{name} 缺少 ontology.ttl",
            )

    def test_tbox_loads_with_all_domains(self):
        graph = load_tbox()
        classes = set(graph.subjects(RDF.type, None))
        self.assertIn(RISK["股权"], classes)
        self.assertIn(RISK["诉讼"], classes)
        self.assertIn(RISK["动作"], classes)

    def test_shapes_conform_on_sample(self):
        store = GraphStore([BASE / "data/sample/sample.ttl"])
        conforms, _, text = validate(
            store.graph, shacl_graph=load_shapes(), inference="rdfs", allow_warnings=True
        )
        self.assertTrue(conforms, text[:800])


if __name__ == "__main__":
    unittest.main()
