"""原文定位。

证据必须能还原到原文的一段文字，而不是只记一个「第 4 行」的字符串。
片段从文件里实际读出来，不接受调用方传入——能自己编的定位等于没有定位。
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from rdflib import RDF, XSD, Literal, URIRef

from core.graph_rdf import RISK


def _snippet(path, line_no):
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    if line_no < 1 or line_no > len(lines):
        raise IndexError(f"{path} 只有 {len(lines)} 行，取不到第 {line_no} 行")
    text = lines[line_no - 1].strip()
    if not text:
        raise ValueError(f"{path} 第 {line_no} 行是空行，不能作为定位")
    return text


def locate_line(graph, evidence, path, line_no, page=None):
    """把证据钉到原文第 line_no 行，片段从文件里读。

    返回定位节点。同一证据重复定位会覆盖旧坐标，避免越积越多。
    """
    snippet = _snippet(path, line_no)
    key = hashlib.sha1(f"{evidence}|{path}|{line_no}".encode("utf-8")).hexdigest()[:12]
    node = URIRef(f"{RISK}定位_{key}")
    graph.set((node, RDF.type, RISK["定位"]))
    graph.set((node, RISK["行号"], Literal(line_no, datatype=XSD.integer)))
    graph.set((node, RISK["原文片段"], Literal(snippet)))
    if page is not None:
        graph.set((node, RISK["页码"], Literal(page, datatype=XSD.integer)))
    graph.set((evidence, RISK["证据定位"], node))
    return node


def resolve(graph, evidence):
    """还原证据对应的原文片段与坐标。"""
    node = graph.value(evidence, RISK["证据定位"])
    if node is None:
        return None
    line = graph.value(node, RISK["行号"])
    page = graph.value(node, RISK["页码"])
    return {
        "line": int(line) if line is not None else None,
        "page": int(page) if page is not None else None,
        "snippet": str(graph.value(node, RISK["原文片段"]) or ""),
    }


def verify(graph, evidence, path):
    """核对片段是否仍存在于原文。内容被改过就会对不上。"""
    located = resolve(graph, evidence)
    if located is None:
        return {"ok": False, "reason": "没有定位"}
    lines = Path(path).read_text(encoding="utf-8").splitlines()
    line = located["line"]
    if line is None or line < 1 or line > len(lines):
        return {"ok": False, "reason": f"行号 {line} 超出范围"}
    current = lines[line - 1].strip()
    if current != located["snippet"]:
        return {
            "ok": False,
            "reason": "原文该行已变化",
            "expected": located["snippet"][:40],
            "actual": current[:40],
        }
    return {"ok": True, "snippet": located["snippet"]}
