"""本体加载：合并各域 TBox，shapes 单独加载。

新增领域只改 domains.DOMAINS，内核不感知具体域。
"""
from pathlib import Path

from rdflib import Graph, Namespace

from domains import DOMAINS

BASE = Path(__file__).resolve().parents[1]
RISK = Namespace("http://example.org/risk#")


def load_tbox(graph=None):
    target = graph if graph is not None else Graph()
    target.bind("", RISK)
    for name in DOMAINS:
        path = BASE / "domains" / name / "ontology.ttl"
        if path.exists():
            target.parse(path, format="turtle")
    return target


def load_shapes():
    shapes = Graph()
    for name in DOMAINS:
        path = BASE / "domains" / name / "shapes.ttl"
        if path.exists():
            shapes.parse(path, format="turtle")
    return shapes


def load_data(graph, files):
    for path in files:
        graph.parse(path, format="turtle")
    return graph
