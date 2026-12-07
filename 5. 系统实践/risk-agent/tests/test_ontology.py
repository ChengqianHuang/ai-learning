import sys
import unittest
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BASE))

from pyshacl import validate
from rdflib import RDF, Graph, Literal, Namespace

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

    def test_shapes_reject_unknown_approval_status(self):
        """审批三态之外的值要被拦住。约束写了就得真能拦住，不然只是摆设。"""
        graph = load_tbox()
        node = RISK["动作_非法状态"]
        graph.add((node, RDF.type, RISK["发起核查"]))
        graph.add((node, RISK["动作名称"], Literal("发起核查")))
        graph.add((node, RISK["审批状态"], Literal("executed")))
        conforms, _, text = validate(
            graph, shacl_graph=load_shapes(), inference="rdfs", allow_warnings=True
        )
        self.assertFalse(conforms, "executed 不在三态内，应判不合规")
        self.assertIn("executed", text)

    def test_shapes_reject_string_date(self):
        """取得日期必须是 xsd:date。纯字符串过不去，这是数据层最容易漏的类型。"""
        graph = load_tbox()
        node = RISK["证据_非法日期"]
        graph.add((node, RDF.type, RISK["证据"]))
        graph.add((node, RISK["文档标题"], Literal("测试")))
        graph.add((node, RISK["文档位置"], Literal("第 1 页")))
        graph.add((node, RISK["取得日期"], Literal("2026-12-06")))
        conforms, _, _ = validate(
            graph, shacl_graph=load_shapes(), inference="rdfs", allow_warnings=True
        )
        self.assertFalse(conforms, "无 datatype 的日期应判不合规")


if __name__ == "__main__":
    unittest.main()
