"""本地文件适配器：离线开发和测试用，也是接口契约的可运行样例。"""
from __future__ import annotations

import hashlib
from datetime import date
from pathlib import Path

from sources.base import Chunk, RawDocument


class LocalFileSource:
    name = "local"

    def __init__(self, root):
        self.root = Path(root)

    def list_documents(self, subject, since=None):
        documents = []
        for path in sorted(self.root.glob("*.txt")):
            content = path.read_bytes()
            documents.append(
                RawDocument(
                    source=self.name,
                    subject=subject,
                    url=str(path),
                    fetched_at=date.today().isoformat(),
                    content=content,
                    media_type="text/plain",
                )
            )
        return documents

    def parse(self, document):
        document_id = hashlib.sha1(document.content).hexdigest()[:12]
        text = document.content.decode("utf-8")
        chunks = []
        for index, block in enumerate(text.split("\n\n"), 1):
            block = block.strip()
            if block:
                chunks.append(
                    Chunk(
                        document_id=document_id,
                        text=block,
                        location=f"第 {index} 段",
                    )
                )
        return chunks
