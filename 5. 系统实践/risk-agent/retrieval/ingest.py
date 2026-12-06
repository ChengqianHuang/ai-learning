"""年报 PDF 切块：按页提取，长页再按段落切开。

块保留页码，检索命中后能直接指到「第几页」，和图谱证据的文档位置对齐。
"""
from __future__ import annotations

import json
import re
import sys
from dataclasses import asdict, dataclass
from pathlib import Path

from pypdf import PdfReader

BASE = Path(__file__).resolve().parents[1]
PDF_DIR = BASE / "data" / "cninfo" / "pdf"
OUTPUT = BASE / "data" / "cninfo" / "chunks.jsonl"

MAX_CHARS = 520
MIN_CHARS = 60


@dataclass
class Chunk:
    doc_id: str
    page: int
    text: str
    section: str


def _clean(text):
    text = text.replace("\u3000", " ")
    text = re.sub(r"[ \t]+", " ", text)
    return re.sub(r"\n{2,}", "\n", text).strip()


def _readable(text):
    """部分页用内嵌字体，提取出来是私用区乱码。中文正文 CJK 占比通常过半。"""
    if len(text) < MIN_CHARS:
        return False
    cjk = sum(1 for char in text if "\u4e00" <= char <= "\u9fff")
    return cjk / len(text) > 0.3


def _sections(text):
    """粗切章节：年报用「第X节」「一、」「（一）」做层级，先把所属章节记下来。"""
    match = re.search(r"(第[一二三四五六七八九十]+节\s*[^\n]{0,30})", text)
    return _clean(match.group(1)) if match else ""


def _split(text, limit=MAX_CHARS):
    sentences = re.split(r"(?<=[。；！？])", text)
    blocks, buffer = [], ""
    for sentence in sentences:
        if len(buffer) + len(sentence) <= limit:
            buffer += sentence
        else:
            if len(buffer) >= MIN_CHARS:
                blocks.append(buffer.strip())
            buffer = sentence
    if len(buffer) >= MIN_CHARS:
        blocks.append(buffer.strip())
    return blocks


def ingest(pdf_paths):
    chunks = []
    for path in pdf_paths:
        reader = PdfReader(str(path))
        doc_id = Path(path).stem
        section = ""
        for index, page in enumerate(reader.pages, 1):
            text = _clean(page.extract_text() or "")
            if not text or not _readable(text):
                continue
            found = _sections(text)
            if found:
                section = found
            for block in _split(text):
                chunks.append(
                    Chunk(doc_id=doc_id, page=index, text=block, section=section)
                )
    return chunks


def main():
    targets = sorted(PDF_DIR.glob("*.pdf"))
    if not targets:
        print("没有找到 PDF")
        return
    chunks = ingest(targets)
    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    with OUTPUT.open("w", encoding="utf-8") as handle:
        for chunk in chunks:
            handle.write(json.dumps(asdict(chunk), ensure_ascii=False) + "\n")
    docs = {chunk.doc_id for chunk in chunks}
    print(f"{len(docs)} 份文档，{len(chunks)} 块，写入 {OUTPUT}")


if __name__ == "__main__":
    sys.exit(main())
