"""LPG 投影：把 RDF 实例投影成属性图，深遍历走这里。

生产环境用 Kùzu 或 Neo4j；本机 Python 3.14 没有 Kùzu wheel（只到 cp312），
用 networkx 代替。投影只读，不反向写 RDF，避免两份数据不一致。
"""
from __future__ import annotations

import networkx as nx
from rdflib import RDF, URIRef

from core.graph_rdf import RISK

RELATIONS = {
    "股权": {"from": "持股人", "to": "被投公司", "weight": "持股比例", "kind": "持股"},
    "任职": {"from": "任职人", "to": "任职公司", "weight": None, "kind": "任职"},
    "担保": {"from": "担保人", "to": "被担保人", "weight": "担保金额", "kind": "担保"},
}

# 股权有五个细分类型。投影时不保住这个差别，「合并范围的子公司」
# 和「通过指数基金持股的参股」在遍历结果里就分不开了。
EQUITY_LABELS = (
    ("纳入合并", "合并范围"),
    ("控股股东", "控股股东"),
    ("实际控制人", "实际控制人"),
    ("名义持有", "名义持有"),
    ("披露持股", "参股"),
)


def _equity_label(kinds, default):
    for key, name in EQUITY_LABELS:
        if key in kinds:
            return name
    return default


class LpgView:
    def __init__(self, rdf_graph, store):
        self.rdd = rdf_graph
        self.store = store
        self.graph = self._build()

    def _build(self):
        graph = nx.MultiDiGraph()
        for node in self.rdd.subjects(RDF.type, RISK["主体"]):
            name = self.rdd.value(node, RISK["名称"]) or self.rdd.value(node, RISK["姓名"])
            graph.add_node(str(node), name=str(name) if name else str(node))
        for ontology_class, spec in RELATIONS.items():
            for relation in self.rdd.subjects(RDF.type, RISK[ontology_class]):
                source = self.rdd.value(relation, RISK[spec["from"]])
                target = self.rdd.value(relation, RISK[spec["to"]])
                if source is None or target is None:
                    continue
                kinds = {
                    str(item).rsplit("#", 1)[-1]
                    for item in self.rdd.objects(relation, RDF.type)
                }
                label = _equity_label(kinds, spec["kind"]) if ontology_class == "股权" else spec["kind"]
                attrs = {"kind": label, "relation": str(relation)}
                if spec["weight"]:
                    value = self.rdd.value(relation, RISK[spec["weight"]])
                    if value is not None:
                        attrs["weight"] = float(value)
                graph.add_edge(str(source), str(target), **attrs)
        return graph

    def summary(self):
        return {
            "nodes": self.graph.number_of_nodes(),
            "edges": self.graph.number_of_edges(),
            "kinds": sorted({data["kind"] for _, _, data in self.graph.edges(data=True)}),
        }

    def distances(self, entity, depth=2):
        """双向 BFS，每个节点记「几跳」和「经由什么关系到达」。

        「名义持有」是托管人代持，不构成控制关系。中央结算同时代持招行和比亚迪，
        若把它当股权边，两家公司会在距离 2 上互相串味——模型实际踩到过这个问题。
        """
        if entity not in self.graph:
            return {}
        distance = {entity: (0, "自身")}
        frontier = [entity]
        for _ in range(depth):
            nxt = []
            for node in frontier:
                linked = set(self.graph.successors(node)) | set(self.graph.predecessors(node))
                for neighbor in linked:
                    if neighbor in distance:
                        continue
                    label = self._edge_label(node, neighbor)
                    if label == "名义持有":
                        continue
                    distance[neighbor] = (distance[node][0] + 1, label)
                    nxt.append(neighbor)
            frontier = nxt
        return distance

    def _edge_label(self, source, target):
        if not self.graph.has_edge(source, target):
            return "未知"
        return self.graph.edges[source, target, 0].get("kind", "未知")

    def events_within(self, entity, depth=2):
        results = []
        for node_id, (hops, label) in self.distances(entity, depth).items():
            for event in self.store.events_of(node_id):
                results.append({**event, "distance": hops, "path": label})
        return results

    def holders_chain(self, entity, max_depth=3):
        """沿逆向持股边回溯，返回所有路径；证据从 RDF 侧补，保持只有一份事实。"""
        paths = []

        def walk(node, path, depth):
            if depth >= max_depth or node not in self.graph:
                return
            for source, _, attrs in self.graph.in_edges(node, data=True):
                if attrs.get("kind") != "持股":
                    continue
                step = {
                    "from": node,
                    "to": source,
                    "name": self.graph.nodes[source].get("name", source),
                    "ratio": attrs.get("weight"),
                    "evidence": self.store.evidence_of(URIRef(attrs["relation"])),
                }
                new_path = path + [step]
                paths.append(new_path)
                walk(source, new_path, depth + 1)

        walk(entity, [], 0)
        return paths
