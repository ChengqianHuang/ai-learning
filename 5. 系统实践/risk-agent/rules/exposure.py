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
    """同一主体多次受罚。

    三条口径，任何一条错都会让数字失真：

    1. 归属：只认决定书列明的受罚机构（:涉及主体 由映射按角色写入），
       不按样本公司分组，否则总行和分行会被算成同一家反复受罚。
    2. 粒度：先按决定 IRI 去重再计数。一条决定挂多个事由是常态，
       按查询行数数会把一份决定数成多次。多受罚方共用的决定，金额不分摊。
    3. 期间：默认累计；传入 context 时按决定日或披露日筛选，含首不含尾。
       缺日期的记录不参与期间统计，单列份数。
    """

    id = "penalty.repeat_offense"

    def evaluate(self, graph, context=None):
        period = (context or {}).get("period") or {}
        basis = period.get("by", "decided")
        start, end = period.get("start"), period.get("end")

        grouped = defaultdict(
            lambda: {"records": [], "known": 0.0, "unknown": 0, "shared": 0, "last": None}
        )
        for record in graph.subjects(RDF.type, RISK["行政处罚"]):
            entities = [str(entity) for entity in graph.objects(record, RISK["涉及主体"])]
            if not entities:
                continue
            moment = graph.value(record, RISK["决定日期"] if basis == "decided" else RISK["披露日期"])
            if start and end:
                # 缺日期不参与期间统计，否则「期间内」的含义会被悄悄放宽。
                if moment is None:
                    continue
                if not (start <= str(moment) < end):
                    continue
            amount = graph.value(record, RISK["涉案金额"])
            value = float(amount) if amount is not None else None
            shared = len(entities) > 1

            for entity in entities:
                slot = grouped[entity]
                slot["records"].append(str(record))
                if shared:
                    # 共用决定无法拆分到各家，只计份数，不计金额。
                    slot["shared"] += 1
                elif value is None:
                    slot["unknown"] += 1
                else:
                    slot["known"] += value
                if moment is not None and (slot["last"] is None or str(moment) > slot["last"]):
                    slot["last"] = str(moment)

        scope = self._scope_label(period, basis)
        signals = []
        for entity, slot in grouped.items():
            count = len(slot["records"])
            if count < 2:
                continue
            # 金额有缺失且已知合计未达阈值时，不能断定总额低于阈值，所以按件数定级。
            severity = "高" if slot["known"] >= PENALTY_HIGH else "中"
            parts = [f"{scope}受行政处罚 {count} 份", f"已知罚款合计 {slot['known'] / 10_000:.0f} 万元"]
            if slot["unknown"]:
                parts.append(f"另有 {slot['unknown']} 份金额未知")
            if slot["shared"]:
                parts.append(f"{slot['shared']} 份为多主体共用、金额未分摊")
            if slot["last"]:
                parts.append(f"最近一份 {slot['last']}")
            signals.append(
                Signal(
                    rule=self.id,
                    entity=entity,
                    severity=severity,
                    kind="处罚频次",
                    message="，".join(parts),
                    refs=slot["records"],
                )
            )
        return signals

    @staticmethod
    def _scope_label(period, basis):
        start, end = period.get("start"), period.get("end")
        if not start or not end:
            return "当前数据集累计"
        word = "作出的决定" if basis == "decided" else "披露的处罚"
        return f"{start} 至 {end} 期间{word}，"


class PenaltyAmountConflict:
    """同一份决定被多个来源报到不同金额。

    规则不能挑一个用——挑哪个都是猜。标记成待核，把两个值都摆出来。
    这类冲突在真实披露里常见：公示页和年报口径不同，或其中一个写错。
    """

    id = "penalty.amount_conflict"

    def evaluate(self, graph, context=None):
        signals = []
        for record in graph.subjects(RDF.type, RISK["行政处罚"]):
            amounts = sorted({float(value) for value in graph.objects(record, RISK["涉案金额"])})
            if len(amounts) < 2:
                continue
            subjects = [str(node).rsplit("#", 1)[-1] for node in graph.objects(record, RISK["涉及主体"])]
            reference = str(graph.value(record, RISK["公开文号"]) or "文号未知")
            signals.append(
                Signal(
                    rule=self.id,
                    entity=subjects[0] if subjects else str(record),
                    severity="中",
                    kind="金额冲突",
                    message=(
                        f"{reference} 有 {len(amounts)} 个不同金额："
                        + "、".join(f"{value / 10_000:.0f} 万元" for value in amounts)
                        + "，需核对原件后确认"
                    ),
                    refs=[str(record)],
                )
            )
        return signals


class GuaranteeExposure:
    """对外担保敞口：缺反担保、金额大的单笔都值得看一眼。"""

    id = "guarantee.exposure"

    def evaluate(self, graph, context=None):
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

    def evaluate(self, graph, context=None):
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

    def evaluate(self, graph, context=None):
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
