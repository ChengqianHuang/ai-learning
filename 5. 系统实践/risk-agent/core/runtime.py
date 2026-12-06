"""运行时容器：图谱、实体解析、动作层组装在一起，工具层只依赖它。"""
from __future__ import annotations

import threading
from pathlib import Path

from core.actions import ActionStore
from core.entity_resolution import EntityResolver
from core.graph_lpg import LpgView
from core.graph_rdf import GraphStore
from rules import RULES
from rules.engine import run as run_rules

BASE = Path(__file__).resolve().parents[1]


class Runtime:
    def __init__(self, data_files=None, evaluate_rules=True):
        files = data_files or [BASE / "data/sample/sample.ttl"]
        self.store = GraphStore(files)
        self.graph = self.store.graph
        self.resolver = EntityResolver(self.graph)
        self.actions = ActionStore(self.graph)
        self.lpg = LpgView(self.graph, self.store)
        self.signals = run_rules(self.graph, RULES) if evaluate_rules else []
        self._retriever = None
        # rdflib 的 SPARQL 解析器共享内部状态，并发查询会抛
        # "Param.postParse2() missing tokenList"。查图谱的工具串行化，
        # 检索不碰图谱，仍然并行。
        self.lock = threading.RLock()

    def refresh_signals(self):
        """图谱被写入后重算规则，否则新抓的指标不会产生信号。"""
        self.signals = run_rules(self.graph, RULES)
        return self.signals

    @property
    def retriever(self):
        """懒加载：模型加载要两三秒，不检索就不付这个代价。"""
        if self._retriever is None:
            from retrieval.index import Retriever

            self._retriever = Retriever()
        return self._retriever
