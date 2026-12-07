"""文档版本。

一条断言指向的不该是「某个 URL」，而是「那个 URL 在某次取得时的内容」。
同一地址内容变了就生成新版本，旧版本保留——否则更正之后，旧结论无法复现。

版本判定只看内容哈希。时间、标题、大小都不参与：
同一个文件重复下两次字节相同，就该复用同一版本。
"""
from __future__ import annotations

import hashlib

from rdflib import RDF, XSD, Literal, URIRef

from core.graph_rdf import RISK


def digest_of(content):
    """内容哈希。传 bytes 或 str 都行，str 按 UTF-8 编码。"""
    if isinstance(content, str):
        content = content.encode("utf-8")
    return "sha256:" + hashlib.sha256(content).hexdigest()


def _latest(graph, nodes):
    return max(nodes, key=lambda node: int(graph.value(node, RISK["版本号"]) or 0))


def register(graph, url, digest, fetched_at, title=None):
    """登记一份文档，返回 (节点, 是否新版本)。

    同地址同哈希复用已有版本；同地址新哈希升版本并链到上一版；新地址从 1 开始。
    """
    existing = [node for node in graph.subjects(RISK["来源地址"], Literal(url))]
    for node in existing:
        if str(graph.value(node, RISK["内容哈希"]) or "") == digest:
            return node, False

    version = int(graph.value(_latest(graph, existing), RISK["版本号"]) or 0) + 1 if existing else 1
    key = hashlib.sha1(f"{url}|{digest}".encode("utf-8")).hexdigest()[:12]
    node = URIRef(f"{RISK}文档_{key}")
    graph.set((node, RDF.type, RISK["文档"]))
    graph.set((node, RISK["来源地址"], Literal(url)))
    graph.set((node, RISK["内容哈希"], Literal(digest)))
    graph.set((node, RISK["版本号"], Literal(version, datatype=XSD.integer)))
    graph.set((node, RISK["取得时间"], Literal(fetched_at, datatype=XSD.dateTime)))
    if title:
        graph.set((node, RISK["文档标题"], Literal(title)))
    if existing:
        graph.set((node, RISK["前一版本"], _latest(graph, existing)))
    return node, True


def attach(graph, evidence, document):
    """证据挂到具体版本的文档上。"""
    graph.set((evidence, RISK["引用文档"], document))
    return evidence


def versions_of(graph, url):
    """某地址的全部版本，按版本号升序。"""
    nodes = [node for node in graph.subjects(RISK["来源地址"], Literal(url))]
    nodes.sort(key=lambda node: int(graph.value(node, RISK["版本号"]) or 0))
    return nodes


def latest_of(graph, url):
    nodes = versions_of(graph, url)
    return nodes[-1] if nodes else None
