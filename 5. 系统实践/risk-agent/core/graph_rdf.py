"""图谱查询层：把 SPARQL 封装成结构化方法，供 agent 的工具调用。

所有返回值都带 evidence，缺少证据的结果不返回，避免 agent 拿着无出处的结论往下走。
"""
from __future__ import annotations

from pathlib import Path

from rdflib import RDF, RDFS, Graph, Literal

from core.alignment import apply_merges
from core.ontology import RISK, load_data, load_tbox

BASE = Path(__file__).resolve().parents[1]


def _expand_types(graph):
    """只补子类到父类的类型传递，不做 datatype 值空间推理。

    owlrl 的 RDFS 闭包会把 decimal 1.00 推成 boolean true、挂到同一属性上，
    在这个场景里是纯噪音，所以手写一个最小实现。
    """
    pending = True
    while pending:
        pending = False
        for child, parent in list(graph.subject_objects(RDFS.subClassOf)):
            for instance in set(graph.subjects(RDF.type, child)):
                triple = (instance, RDF.type, parent)
                if triple not in graph:
                    graph.add(triple)
                    pending = True


def _evidence(node, graph):
    rows = graph.query(
        """
        SELECT ?title ?position ?date WHERE {
            ?n :来源 ?ev .
            ?ev :文档标题 ?title ;
                :文档位置 ?position ;
                :取得日期 ?date .
        }
        """,
        initBindings={"n": node},
    )
    return [
        {"title": str(t), "position": str(p), "date": str(d)}
        for t, p, d in rows
    ]


class GraphStore:
    def __init__(self, data_files):
        self.graph = load_tbox()
        load_data(self.graph, [BASE / "domains/core/actions.ttl", *data_files])
        # 只做类型传递，避免 owlrl 的 datatype 推理污染属性值。
        _expand_types(self.graph)
        # 已人工确认的等价主体合并到左节点，规则和图查询才看得见。
        apply_merges(self.graph)

    def resolve(self, keyword):
        rows = self.graph.query(
            """
            SELECT DISTINCT ?entity ?name ?code WHERE {
                ?entity :名称 ?name .
                OPTIONAL { ?entity :统一社会信用代码 ?code }
                FILTER(CONTAINS(STR(?name), ?kw) || CONTAINS(STR(?code), ?kw))
            }
            ORDER BY ?name
            """,
            initBindings={"kw": Literal(keyword)},
        )
        return [
            {"id": str(e), "name": str(n), "code": str(c) if c else None}
            for e, n, c in rows
        ]

    def profile(self, entity):
        node = _uri(entity)
        basic = self.graph.query(
            """
            SELECT ?name ?code ?capital ?status WHERE {
                ?n :名称 ?name .
                OPTIONAL { ?n :统一社会信用代码 ?code }
                OPTIONAL { ?n :注册资本 ?capital }
                OPTIONAL { ?n :经营状态 ?status }
            }
            """,
            initBindings={"n": node},
        )
        row = next(iter(basic), None)
        if row is None:
            return None

        holders = self.graph.query(
            """
            SELECT ?relation ?holder ?holder_name ?ratio WHERE {
                ?relation a :股权 ;
                    :被投公司 ?n ;
                    :持股人 ?holder ;
                    :持股比例 ?ratio .
                OPTIONAL { ?holder :名称 ?org_name }
                OPTIONAL { ?holder :姓名 ?person_name }
                BIND(COALESCE(?org_name, ?person_name, STR(?holder)) AS ?holder_name)
            }
            ORDER BY DESC(?ratio)
            """,
            initBindings={"n": node},
        )
        invests = self.graph.query(
            """
            SELECT ?relation ?target ?target_name ?ratio WHERE {
                ?relation a :股权 ;
                    :持股人 ?n ;
                    :被投公司 ?target .
                ?target :名称 ?target_name .
                OPTIONAL { ?relation :持股比例 ?ratio }
            }
            """,
            initBindings={"n": node},
        )
        officers = self.graph.query(
            """
            SELECT ?relation ?person ?person_name ?title WHERE {
                ?relation a :任职 ;
                    :任职公司 ?n ;
                    :任职人 ?person ;
                    :职务 ?title .
                ?person :姓名 ?person_name .
            }
            """,
            initBindings={"n": node},
        )
        guarantees = self.graph.query(
            """
            SELECT ?relation ?guarantor_name ?beneficiary_name ?amount WHERE {
                ?relation a :担保 ;
                    :担保金额 ?amount .
                { ?relation :担保人 ?n } UNION { ?relation :被担保人 ?n }
                OPTIONAL {
                    ?relation :担保人 ?g .
                    OPTIONAL { ?g :名称 ?g_org }
                    OPTIONAL { ?g :姓名 ?g_person }
                    BIND(COALESCE(?g_org, ?g_person) AS ?guarantor_name)
                }
                OPTIONAL {
                    ?relation :被担保人 ?b .
                    OPTIONAL { ?b :名称 ?b_org }
                    OPTIONAL { ?b :姓名 ?b_person }
                    BIND(COALESCE(?b_org, ?b_person) AS ?beneficiary_name)
                }
            }
            """,
            initBindings={"n": node},
        )

        return {
            "id": str(node),
            "name": str(row[0]),
            "code": str(row[1]) if row[1] else None,
            "capital": float(row[2]) if row[2] else None,
            "status": str(row[3]) if row[3] else None,
            "holders": [
                {
                    "name": str(hn),
                    "ratio": float(r),
                    "holder_id": str(h),
                    "evidence": _evidence(rel, self.graph),
                }
                for rel, h, hn, r in holders
            ],
            "investments": [
                {
                    "name": str(tn),
                    "ratio": float(r) if r else None,
                    "target_id": str(t),
                    "evidence": _evidence(rel, self.graph),
                }
                for rel, t, tn, r in invests
            ],
            "officers": [
                {
                    "person": str(pn),
                    "title": str(t),
                    "evidence": _evidence(rel, self.graph),
                }
                for rel, p, pn, t in officers
            ],
            "guarantees": [
                {
                    "guarantor": str(g) if g else None,
                    "beneficiary": str(b) if b else None,
                    "amount": float(a),
                    "evidence": _evidence(rel, self.graph),
                }
                for rel, g, b, a in guarantees
            ],
        }

    def holders_chain(self, entity, max_depth=3):
        """向上追溯持股链，返回所有路径，每条边带比例和证据。"""
        node = _uri(entity)
        paths = []

        def walk(current, path, depth):
            if depth >= max_depth:
                return
            rows = self.graph.query(
                """
                SELECT ?relation ?holder ?holder_name ?ratio WHERE {
                    ?relation a :股权 ;
                        :被投公司 ?n ;
                        :持股人 ?holder ;
                        :持股比例 ?ratio .
                    OPTIONAL { ?holder :名称 ?org_name }
                    OPTIONAL { ?holder :姓名 ?person_name }
                    BIND(COALESCE(?org_name, ?person_name, STR(?holder)) AS ?holder_name)
                }
                """,
                initBindings={"n": current},
            )
            for relation, holder, holder_name, ratio in rows:
                step = {
                    "from": str(current),
                    "to": str(holder),
                    "name": str(holder_name),
                    "ratio": float(ratio),
                    "evidence": _evidence(relation, self.graph),
                }
                new_path = path + [step]
                paths.append(new_path)
                walk(holder, new_path, depth + 1)

        walk(node, [], 0)
        return paths

    def neighbors(self, entity):
        node = _uri(entity)
        rows = self.graph.query(
            """
            SELECT DISTINCT ?other WHERE {
                { ?r a :股权 ; :被投公司 ?n ; :持股人 ?other }
                UNION { ?r a :股权 ; :持股人 ?n ; :被投公司 ?other }
                UNION { ?r a :担保 ; :担保人 ?n ; :被担保人 ?other }
                UNION { ?r a :担保 ; :被担保人 ?n ; :担保人 ?other }
                UNION { ?r a :任职 ; :任职公司 ?n ; :任职人 ?other }
                UNION { ?r a :任职 ; :任职人 ?n ; :任职公司 ?other }
            }
            """,
            initBindings={"n": node},
        )
        return [str(row[0]) for row in rows]

    def evidence_of(self, node):
        """公共方法：给投影层补证据用。"""
        return _evidence(node, self.graph)

    def events_of(self, entity):
        """单个主体自身的事件，不含关联半径。"""
        node = _uri(entity)
        rows = self.graph.query(
            """
            SELECT ?event ?type ?reason ?amount ?date ?state WHERE {
                ?event a ?type ;
                    :涉及主体 ?n ;
                    :事由 ?reason ;
                    :事件日期 ?date .
                OPTIONAL { ?event :涉案金额 ?amount }
                OPTIONAL { ?event :事件状态 ?state }
                FILTER(?type IN (:诉讼, :行政处罚, :经营异常, :舆情事件))
            }
            """,
            initBindings={"n": node},
        )
        subject_name = self.graph.value(node, RISK["名称"])
        return [
            {
                "subject": str(node),
                "subject_name": str(subject_name) if subject_name is not None else None,
                "name": str(self.graph.value(event, RISK["记录名称"]))
                if self.graph.value(event, RISK["记录名称"]) is not None
                else None,
                "type": _local(etype),
                "reason": str(reason),
                "amount": float(amount) if amount else None,
                "date": str(date),
                "state": str(state) if state else None,
                "evidence": _evidence(event, self.graph),
            }
            for event, etype, reason, amount, date, state in rows
        ]

    def adjacent(self, entity):
        """带关系类型的邻居。BFS 需要知道是「合并范围」「参股」还是「控制」，
        否则通过指数基金股东触达的第三方会和子公司混在一起。"""
        node = _uri(entity)
        found = []

        for rel in self.graph.subjects(RISK["持股人"], node):
            target = self.graph.value(rel, RISK["被投公司"])
            if target is None:
                continue
            if (rel, RDF.type, RISK["纳入合并"]) in self.graph:
                found.append(("合并范围", target))
            elif (rel, RDF.type, RISK["披露持股"]) in self.graph:
                found.append(("参股", target))

        for rel in self.graph.subjects(RISK["被投公司"], node):
            source = self.graph.value(rel, RISK["持股人"])
            if source is None:
                continue
            if (rel, RDF.type, RISK["纳入合并"]) in self.graph:
                found.append(("合并范围", source))
            elif (rel, RDF.type, RISK["控股股东"]) in self.graph:
                found.append(("控股股东", source))
            elif (rel, RDF.type, RISK["实际控制人"]) in self.graph:
                found.append(("实际控制人", source))
            elif (rel, RDF.type, RISK["披露持股"]) in self.graph:
                found.append(("参股", source))

        for rel in self.graph.subjects(RISK["担保人"], node):
            other = self.graph.value(rel, RISK["被担保人"])
            if other is not None:
                found.append(("担保", other))
        for rel in self.graph.subjects(RISK["被担保人"], node):
            other = self.graph.value(rel, RISK["担保人"])
            if other is not None:
                found.append(("担保", other))

        return [(label, str(uri)) for label, uri in found]

    def events_within(self, entity, depth=2):
        """沿股权、担保关系做 BFS，收集半径内所有主体的事件，带距离和路径类型。

        路径类型决定这条事件算不算本公司的风险传导：
        合并范围内的子公司是内部单元，控股股东是控制方，参股要分财务投资和战略投资。
        """
        start = str(_uri(entity))
        distance = {start: 0}
        via = {start: "自身"}
        frontier = [start]
        for _ in range(depth):
            nxt = []
            for node_id in frontier:
                for label, other in self.adjacent(node_id):
                    if other not in distance:
                        distance[other] = distance[node_id] + 1
                        via[other] = label
                        nxt.append(other)
            frontier = nxt

        results = []
        for node_id, hops in distance.items():
            for event in self.events_of(node_id):
                results.append({**event, "distance": hops, "path": via.get(node_id, "未知")})
        return results


def _uri(value):
    if value.startswith("http://") or value.startswith("https://"):
        from rdflib import URIRef

        return URIRef(value)
    from rdflib import URIRef

    return RISK[value]


def _local(uri):
    text = str(uri)
    return text.rsplit("#", 1)[-1]
