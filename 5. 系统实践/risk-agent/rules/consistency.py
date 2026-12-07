"""交易凭证一致性规则：金额、对手方、信息完整性。"""
from __future__ import annotations

from core.ontology import RISK
from rules.engine import Signal

AGENCY_ROLE = "披露所列机关"


def _amount(graph, node):
    value = graph.value(node, RISK["金额"])
    return float(value) if value is not None else None


def _name(graph, node):
    return str(graph.value(node, RISK["记录名称"]) or str(node).rsplit("#", 1)[-1])


def _owner(graph, node):
    owner = graph.value(node, RISK["所属样本公司"])
    return str(owner) if owner is not None else None


def _actors(graph, record):
    rows = graph.query(
        """
        SELECT ?actor ?role WHERE {
            ?record :参与角色集 ?role_node .
            ?role_node :角色主体 ?actor ; :角色名称 ?role .
        }
        """,
        initBindings={"record": record},
    )
    return {str(actor) for actor, role in rows if str(role) != AGENCY_ROLE}


class AmountConsistency:
    id = "cash.amount_consistency"
    name = "凭证金额一致性"
    threshold = 0.01

    def evaluate(self, graph, context=None):
        signals = []
        rows = graph.query(
            """
            SELECT ?left ?right WHERE {
                ?link a :同一商业过程 ; :关系起点 ?left ; :关系终点 ?right .
            }
            """
        )
        for left, right in rows:
            a, b = _amount(graph, left), _amount(graph, right)
            if a is None or b is None or max(a, b) == 0:
                continue
            gap = abs(a - b) / max(a, b)
            if gap > self.threshold:
                owner = _owner(graph, left) or _owner(graph, right)
                if owner is None:
                    continue
                signals.append(
                    Signal(
                        rule=self.id,
                        entity=owner,
                        severity="中",
                        kind="凭证金额不一致",
                        message=(
                            f"{_name(graph, left)}（{a:,.0f}）与 "
                            f"{_name(graph, right)}（{b:,.0f}）差 {gap:.1%}"
                        ),
                        refs=[str(left), str(right)],
                    )
                )
        return signals


class MissingAmount:
    id = "cash.missing_amount"
    name = "合同金额缺失"

    def evaluate(self, graph, context=None):
        signals = []
        rows = graph.query(
            """
            SELECT ?record ?name WHERE {
                ?record a :合同记录 ; :记录名称 ?name .
                FILTER NOT EXISTS { ?record :金额 ?any }
            }
            """
        )
        for record, name in rows:
            owner = _owner(graph, record)
            if owner is None:
                continue
            signals.append(
                Signal(
                    rule=self.id,
                    entity=owner,
                    severity="低",
                    kind="凭证信息缺失",
                    message=f"{name} 未录合同金额，无法与发票、物流逐项比对",
                    refs=[str(record)],
                )
            )
        return signals


class CounterpartyConsistency:
    id = "cash.counterparty_consistency"
    name = "交易对手一致性"

    def evaluate(self, graph, context=None):
        signals = []
        rows = graph.query(
            """
            SELECT ?contract ?other ?kind WHERE {
                ?link a ?kind ; :关系终点 ?contract ; :关系起点 ?other .
                FILTER(?kind IN (:发票对应合同, :履约对应合同))
            }
            """
        )
        for contract, other, kind in rows:
            left = _actors(graph, contract)
            right = _actors(graph, other)
            if not left or not right or left & right:
                continue
            owner = _owner(graph, contract) or _owner(graph, other)
            if owner is None:
                continue
            signals.append(
                Signal(
                    rule=self.id,
                    entity=owner,
                    severity="高",
                    kind="交易对手不一致",
                    message=(
                        f"{_name(graph, contract)} 的参与方与"
                        f"{_name(graph, other)} 无交集"
                    ),
                    refs=[str(contract), str(other)],
                )
            )
        return signals


class UnpaidRatio:
    id = "cash.unpaid_ratio"
    name = "未付货款占比"
    threshold = 0.05

    def evaluate(self, graph, context=None):
        signals = []
        rows = graph.query(
            """
            SELECT ?litigation ?delivery WHERE {
                ?link a :凭证佐证 ; :关系起点 ?litigation ; :关系终点 ?delivery .
                ?delivery a :物流记录 .
            }
            """
        )
        for litigation, delivery in rows:
            claim = _amount(graph, litigation)
            delivered = _amount(graph, delivery)
            if claim is None or delivered is None or delivered == 0:
                continue
            ratio = claim / delivered
            if ratio <= self.threshold:
                continue
            owner = _owner(graph, delivery) or _owner(graph, litigation)
            if owner is None:
                continue
            signals.append(
                Signal(
                    rule=self.id,
                    entity=owner,
                    severity="中" if ratio < 0.3 else "高",
                    kind="货款回收风险",
                    message=(
                        f"{_name(graph, litigation)} 主张 {claim:,.0f}，"
                        f"占已交付金额 {delivered:,.0f} 的 {ratio:.1%}"
                    ),
                    refs=[str(litigation), str(delivery)],
                )
            )
        return signals
