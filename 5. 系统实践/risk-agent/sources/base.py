"""数据源适配器协议。新增来源只实现这两个方法，内核不改。"""
from __future__ import annotations

from dataclasses import dataclass, field
from typing import Protocol, runtime_checkable


@dataclass
class RawDocument:
    source: str
    subject: str
    url: str
    fetched_at: str
    content: bytes
    media_type: str


@dataclass
class Chunk:
    document_id: str
    text: str
    location: str
    metadata: dict = field(default_factory=dict)


@runtime_checkable
class SourceAdapter(Protocol):
    name: str

    def list_documents(self, subject: str, since: str | None = None) -> list[RawDocument]:
        ...

    def parse(self, document: RawDocument) -> list[Chunk]:
        ...
