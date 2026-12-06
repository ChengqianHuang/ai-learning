"""向量索引：e5-small 编码，numpy 存盘，检索走余弦相似度。

E5 系列要求查询加 "query: " 前缀、文档加 "passage: " 前缀，漏掉会明显掉点。
"""
from __future__ import annotations

import json
from pathlib import Path

import numpy as np

BASE = Path(__file__).resolve().parents[1]
CHUNKS = BASE / "data" / "cninfo" / "chunks.jsonl"
VECTORS = BASE / "data" / "cninfo" / "vectors.npy"
META = BASE / "data" / "cninfo" / "chunk_meta.jsonl"

MODEL_NAME = "intfloat/multilingual-e5-small"


class Retriever:
    def __init__(self, model_name=MODEL_NAME):
        from sentence_transformers import SentenceTransformer

        self.model = SentenceTransformer(model_name, local_files_only=True)
        self.chunks = []
        self.vectors = None
        if VECTORS.exists() and META.exists():
            self.vectors = np.load(VECTORS)
            self.chunks = [
                json.loads(line)
                for line in META.read_text(encoding="utf-8").splitlines()
                if line.strip()
            ]

    def build(self):
        rows = [
            json.loads(line)
            for line in CHUNKS.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
        texts = ["passage: " + row["text"] for row in rows]
        vectors = self.model.encode(
            texts, normalize_embeddings=True, batch_size=32, show_progress_bar=False
        )
        np.save(VECTORS, vectors)
        with META.open("w", encoding="utf-8") as handle:
            for row in rows:
                handle.write(json.dumps(row, ensure_ascii=False) + "\n")
        self.vectors = vectors
        self.chunks = rows
        return len(rows)

    def search(self, query, top_k=5, doc_id=None, min_score=0.0):
        if self.vectors is None or not self.chunks:
            raise RuntimeError("索引未构建，先跑 retrieval.index build")
        encoded = self.model.encode(["query: " + query], normalize_embeddings=True)
        scores = (self.vectors @ encoded[0]).tolist()
        order = np.argsort(scores)[::-1]
        results = []
        for index in order:
            row = self.chunks[int(index)]
            if doc_id and row["doc_id"] != doc_id:
                continue
            if scores[int(index)] < min_score:
                break
            results.append(
                {
                    "doc_id": row["doc_id"],
                    "page": row["page"],
                    "section": row["section"],
                    "text": row["text"],
                    "score": round(scores[int(index)], 3),
                }
            )
            if len(results) >= top_k:
                break
        return results


def main():
    retriever = Retriever()
    count = retriever.build()
    print(f"已索引 {count} 块，向量维度 {retriever.vectors.shape[1]}")


if __name__ == "__main__":
    main()
