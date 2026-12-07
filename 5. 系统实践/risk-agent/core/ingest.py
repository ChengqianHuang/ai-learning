"""把外部指标写进图谱。

数据源只负责取数，写图逻辑集中在这里，换多少个源都走同一条路。
同一个主体 + 指标 + 期间重复抓取是幂等的：节点 IRI 由这三者算哈希决定。
"""
from __future__ import annotations

import hashlib
from datetime import date

from rdflib import RDF, XSD, Literal, URIRef

from core.graph_rdf import RISK, _uri

SCOPE_NAME = "合并"


def _digest(*parts) -> str:
    key = "|".join(str(part) for part in parts)
    return hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]


def _metric_node(graph, name):
    """指标是易变枚举，建成个体；同名复用，不重复创建。"""
    for node in graph.subjects(RISK["指标名称"], Literal(name)):
        return node
    node = URIRef(f"{RISK}指标_{_digest(name)}")
    graph.add((node, RDF.type, RISK["指标"]))
    graph.add((node, RISK["指标名称"], Literal(name)))
    return node


def _scope_node(graph):
    for node in graph.subjects(RISK["范围名称"], Literal(SCOPE_NAME)):
        return node
    node = URIRef(f"{RISK}范围_{_digest(SCOPE_NAME)}")
    graph.add((node, RDF.type, RISK["统计范围"]))
    graph.add((node, RISK["范围名称"], Literal(SCOPE_NAME)))
    return node


def _evidence_node(graph, metric):
    stamp = date.today().isoformat()
    key = _digest(metric.source, metric.name, metric.period)
    node = URIRef(f"{RISK}证据_{key}")
    graph.set((node, RDF.type, RISK["证据"]))
    graph.set((node, RISK["文档标题"], Literal(f"{metric.source}·{metric.statement}")))
    graph.set((node, RISK["文档位置"], Literal(f"报告期 {metric.period} 第 {metric.row + 1} 行")))
    # 必须是 xsd:date，纯字符串过不了 SHACL 的 datatype 约束。
    graph.set((node, RISK["取得日期"], Literal(stamp, datatype=XSD.date)))
    return node


def _decimal(value):
    """rdflib 用 Python 数值配 xsd:decimal 会生成 SHACL 判不过的字面量，
    必须走字符串构造。金额保留两位小数足够。"""
    from decimal import Decimal

    return Literal(str(Decimal(str(value)).quantize(Decimal("0.01"))), datatype=XSD.decimal)


def ingest_metrics(graph, company, metrics):
    """写入指标观测，返回写入条数。"""
    subject = _uri(company)
    scope = _scope_node(graph)
    for metric in metrics:
        node = URIRef(f"{RISK}观测_{_digest(company, metric.name, metric.period)}")
        graph.set((node, RDF.type, RISK["指标观测"]))
        graph.set((node, RISK["指标主体"], subject))
        graph.set((node, RISK["观测指标"], _metric_node(graph, metric.name)))
        graph.set((node, RISK["观测范围"], scope))
        graph.set((node, RISK["标准值"], _decimal(metric.value)))
        graph.set((node, RISK["标准单位"], Literal("人民币元")))
        graph.set((node, RISK["原文数值"], _decimal(metric.value)))
        graph.set((node, RISK["原文单位"], Literal(metric.unit)))
        graph.set((node, RISK["观察日期"], Literal(metric.period)))
        graph.set((node, RISK["报告年度"], Literal(metric.period[:4])))
        graph.set((node, RISK["来源"], _evidence_node(graph, metric)))
    return len(metrics)
