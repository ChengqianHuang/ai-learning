"""凭证链之外的暴露型规则：处罚频次、对外担保、孤立凭证。

原有五条规则都围绕「合同—发票—物流」，只对建筑、贸易类公司有效。
银行只有处罚记录，能源公司只有物流记录，消费公司只有发票记录，全都不触发。
这三条补的就是这类记录类型。
"""
from __future__ import annotations

from collections import defaultdict

from rdflib import RDF

from core.ontology import RISK
from rules.engine import Signal

PENALTY_HIGH = 1_000_000  # 单次处罚过百万算高
GUARANTEE_HIGH = 50_000_000  # 单笔担保过五千万算高
OPEN_STATES = ("执行中", "有效", "未履行完毕", "存续")


class RepeatOffense:
    """同一主体多次受罚：次数本身是信号，金额只是加权。"""

    id = "penalty.repeat_offense"

    def evaluate(self, graph):
        rows = graph.query(
            """
            SELECT ?entity ?record ?date ?reason WHERE {
                ?record a :行政处罚 ;
                    :涉及主体 ?entity ;
                    :事件日期 ?date ;
                    :事由 ?reason .
            }
            """
        )
        grouped = defaultdict(list)
        for entity, record, moment, reason in rows:
            amount = graph.value(record, RISK["涉案金额"])
            grouped[str(entity)].append(
                {
                    "record": str(record),
                    "date": str(moment),
                    "reason": str(reason),
                    "amount": float(amount) if amount is not None else 0.0,
                }
            )

        signals = []
        for entity, items in grouped.items():
            if len(items) < 2:
                continue
            total = sum(item["amount"] for item in items)
            severity = "高" if total >= PENALTY_HIGH else "中"
            items.sort(key=lambda item: item["date"])
            signals.append(
                Signal(
                    rule=self.id,
                    entity=entity,
                    severity=severity,
                    kind="处罚频次",
                    message=(
                        f"报告期内受行政处罚 {len(items)} 次，合计 "
                        f"{total / 10_000:.0f} 万元，最近一次 {items[-1]['date']}："
                        f"{items[-1]['reason'][:30]}"
                    ),
                    refs=[item["record"] for item in items],
                )
            )
        return signals


class GuaranteeExposure:
    """对外担保敞口：缺反担保、金额大的单笔都值得看一眼。"""

    id = "guarantee.exposure"

    def evaluate(self, graph):
        rows = graph.query(
            """
            SELECT ?entity ?record ?name WHERE {
                ?record a :担保 ; :担保人 ?entity ; :记录名称 ?name .
            }
            """
        )
        signals = []
        for entity, record, name in rows:
            amount = graph.value(record, RISK["担保金额"]) or graph.value(record, RISK["金额"])
            state = graph.value(record, RISK["记录状态"])
            value = float(amount) if amount is not None else None
            if value is None or value < GUARANTEE_HIGH:
                continue
            severity = "高" if value >= GUARANTEE_HIGH * 2 else "中"
            signals.append(
                Signal(
                    rule=self.id,
                    entity=str(entity),
                    severity=severity,
                    kind="担保敞口",
                    message=(
                        f"{name} 单笔担保 {value / 100_000_000:.2f} 亿元"
                        + (f"，状态「{state}」" if state is not None else "")
                    ),
                    refs=[str(record)],
                )
            )
        return signals


class NegativeOperatingCashflow:
    """经营活动现金流为负：利润和现金背离，是财务质量最直接的信号之一。

    这条规则吃的是新抓进来的指标，老数据集没有财务数据，自然也不会有信号。
    """

    id = "cashflow.negative_operating"

    def evaluate(self, graph):
        rows = graph.query(
            """
            SELECT ?observation ?entity ?value ?period WHERE {
                ?observation a :指标观测 ;
                    :指标主体 ?entity ;
                    :观测指标 ?metric ;
                    :标准值 ?value ;
                    :观察日期 ?period .
                ?metric :指标名称 "经营活动产生的现金流量净额" .
            }
            """
        )
        signals = []
        for observation, entity, value, period in rows:
            if float(value) >= 0:
                continue
            signals.append(
                Signal(
                    rule=self.id,
                    entity=str(entity),
                    severity="中",
                    kind="现金流为负",
                    message=f"{period} 经营活动产生的现金流量净额 {float(value) / 100_000_000:.2f} 亿元",
                    refs=[str(observation)],
                )
            )
        return signals


class OrphanVoucher:
    """有发票或物流却没有任何合同：凭证链断开，无法做三方核对。"""

    id = "cash.orphan_voucher"

    def evaluate(self, graph):
        signals = []
        companies = list(graph.subjects(RISK["所属样本公司"], None))
        mapping = defaultdict(set)
        for record in companies:
            company = graph.value(record, RISK["所属样本公司"])
            for kind in graph.objects(record, RDF.type):
                mapping[str(company)].add(str(kind).rsplit("#", 1)[-1])

        for entity, kinds in mapping.items():
            has_contract = "合同记录" in kinds
            sides = [k for k in ("发票记录", "物流记录") if k in kinds]
            if has_contract or not sides:
                continue
            signals.append(
                Signal(
                    rule=self.id,
                    entity=entity,
                    severity="低",
                    kind="凭证链断裂",
                    message=(
                        f"存在{'、'.join(sides)}记录，但没有对应合同，"
                        "无法做合同—发票—物流三方核对"
                    ),
                    refs=[],
                )
            )
        return signals
