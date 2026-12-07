"""规则引擎：每个规则输入图快照，输出信号；信号写回图谱。

信号 IRI 由「规则 id + 主体 + 描述」哈希生成，重复执行不会堆出多份。
"""
from __future__ import annotations

import hashlib
from dataclasses import dataclass, field
from typing import Protocol

from rdflib import RDF, Literal, URIRef

from core.ontology import RISK


@dataclass
class Signal:
    rule: str
    entity: str
    severity: str
    kind: str
    message: str
    refs: list[str] = field(default_factory=list)


class Rule(Protocol):
    id: str

    def evaluate(self, graph, context=None) -> list[Signal]:
        ...


def run(graph, rules, write=True, context=None):
    """context 目前只承载统计期间：{"period": {"by": "decided"|"disclosed",
    "start": "2025-01-01", "end": "2026-01-01"}}。不传就按「当前数据集累计」。"""
    signals = []
    for rule in rules:
        produced = rule.evaluate(graph, context)
        for signal in produced:
            signal.rule = rule.id
        signals.extend(produced)
    if write:
        persist(graph, signals)
    return signals


def persist(graph, signals):
    for signal in signals:
        key = f"{signal.rule}|{signal.entity}|{signal.message}"
        digest = hashlib.sha1(key.encode("utf-8")).hexdigest()[:12]
        iri = RISK[f"信号_{digest}"]
        graph.add((iri, RDF.type, RISK["风险信号"]))
        graph.add((iri, RISK["信号主体"], URIRef(signal.entity)))
        graph.add((iri, RISK["信号类型"], Literal(signal.kind)))
        graph.add((iri, RISK["信号等级"], Literal(signal.severity)))
        graph.add((iri, RISK["信号描述"], Literal(signal.message)))
        graph.add((iri, RISK["产生规则"], Literal(signal.rule)))
        for ref in signal.refs:
            node = URIRef(ref)
            graph.add((iri, RISK["信号依据"], node))
    return signals


def collect(graph, entity=None):
    query = """
    SELECT ?signal ?subject ?kind ?severity ?message ?rule WHERE {
        ?signal a :风险信号 ;
            :信号主体 ?subject ;
            :信号类型 ?kind ;
            :信号等级 ?severity ;
            :信号描述 ?message ;
            :产生规则 ?rule .
    }
    """
    rows = graph.query(query)
    results = []
    for signal, subject, kind, severity, message, rule in rows:
        if entity and str(subject) != str(entity):
            continue
        results.append(
            {
                "id": str(signal),
                "subject": str(subject),
                "kind": str(kind),
                "severity": str(severity),
                "message": str(message),
                "rule": str(rule),
                "refs": [str(ref) for ref in graph.objects(signal, RISK["信号依据"])],
            }
        )
    return results
