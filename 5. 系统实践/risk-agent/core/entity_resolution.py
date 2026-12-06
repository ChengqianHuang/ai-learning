"""实体解析：信用代码优先，其次别名，最后名称相似度。

低置信度的查询不直接返回结果，写入复核队列等人确认。
"""
from __future__ import annotations

import json
from datetime import datetime
from difflib import SequenceMatcher
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
QUEUE_FILE = BASE / "data" / "review" / "queue.jsonl"

# 按长度降序，先剥长后缀，避免「集团有限公司」被拆成「集团」+「有限公司」。
SUFFIXES = ["股份有限公司", "有限责任公司", "集团有限公司", "有限公司", "集团", "公司"]

CONFIDENT = 0.85
FUZZY = 0.6


def normalize(text):
    value = text.strip()
    for suffix in SUFFIXES:
        value = value.replace(suffix, "")
    for space in (" ", "\u3000", "\t"):
        value = value.replace(space, "")
    return value.casefold()


class EntityResolver:
    def __init__(self, graph):
        self.graph = graph
        self.entities = self._load()

    def _load(self):
        rows = self.graph.query(
            """
            SELECT ?node ?name ?code ?alias ?former WHERE {
                ?node :名称 ?name .
                OPTIONAL { ?node :统一社会信用代码 ?code }
                OPTIONAL { ?node :别名 ?alias }
                OPTIONAL { ?node :曾用名 ?former }
            }
            """
        )
        grouped = {}
        for node, name, code, alias, former in rows:
            key = str(node)
            entry = grouped.setdefault(
                key, {"id": key, "name": str(name), "code": None, "aliases": set()}
            )
            if code:
                entry["code"] = str(code)
            if alias:
                entry["aliases"].add(str(alias))
            if former:
                entry["aliases"].add(str(former))
        return list(grouped.values())

    def resolve(self, query):
        raw = query.strip()
        norm = normalize(raw)
        scored = []

        for entity in self.entities:
            if entity["code"] and raw == entity["code"]:
                scored.append((1.0, "信用代码", entity))
                continue
            if raw == entity["name"]:
                scored.append((0.95, "全名", entity))
                continue
            if raw in entity["aliases"]:
                scored.append((0.9, "别名", entity))
                continue
            if norm and norm == normalize(entity["name"]):
                scored.append((0.85, "归一化名称", entity))
                continue
            alias_ratio = max(
                (SequenceMatcher(None, norm, normalize(alias)).ratio() for alias in entity["aliases"]),
                default=0.0,
            )
            name_ratio = SequenceMatcher(None, norm, normalize(entity["name"])).ratio()
            ratio = max(alias_ratio, name_ratio)
            if ratio >= FUZZY:
                scored.append((round(ratio, 3), "相似度", entity))

        scored.sort(key=lambda item: -item[0])
        candidates = [
            {
                "id": entity["id"],
                "name": entity["name"],
                "code": entity["code"],
                "score": score,
                "match": method,
            }
            for score, method, entity in scored[:5]
        ]
        best = candidates[0]["score"] if candidates else 0.0
        needs_review = best < CONFIDENT
        if needs_review:
            self._enqueue(raw, candidates)
        return {
            "query": raw,
            "candidates": candidates,
            "needs_review": needs_review,
            "policy": "score >= 0.85 直接采用，低于则进复核队列",
        }

    def _enqueue(self, query, candidates):
        QUEUE_FILE.parent.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "query": query,
            "candidates": candidates,
        }
        with QUEUE_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")

    def queue_tail(self, limit=5):
        if not QUEUE_FILE.exists():
            return []
        lines = QUEUE_FILE.read_text(encoding="utf-8").splitlines()[-limit:]
        return [json.loads(line) for line in lines if line.strip()]
