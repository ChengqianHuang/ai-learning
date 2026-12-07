"""关联方交易规则：交易对手是否与样本公司存在股权或治理关系。"""
from __future__ import annotations

from rdflib import RDF

from core.ontology import RISK
from rules.engine import Signal

AGENCY_ROLE = "披露所列机关"
HIGH_RELATIONS = {"控股股东", "实际控制人"}
MID_RELATIONS = {"披露持股", "名义持有", "纳入合并", "非合并权益", "间接持股"}
ALLOWED_RELATIONS = HIGH_RELATIONS | MID_RELATIONS

# 合并范围内的子公司是内部单元，合并报表层面内部交易抵销，不构成对外的利益输送风险。
# 混在关联交易里报会让报告失真，所以单独归类、降级。
CONSOLIDATED = {"纳入合并"}


class RelatedPartyTransaction:
    id = "party.related_transaction"
    name = "关联方参与交易"

    def evaluate(self, graph, context=None):
        signals = []
        rows = graph.query(
            """
            SELECT DISTINCT ?record ?company ?actor ?relation WHERE {
                ?record :所属样本公司 ?company ;
                    :参与角色集 ?role_node .
                ?role_node :角色主体 ?actor ; :角色名称 ?role_name .
                FILTER(?role_name != "披露所列机关")
                FILTER(?actor != ?company)
                {
                    ?relation :持股人 ?actor ; :被投公司 ?company .
                } UNION {
                    ?relation :持股人 ?company ; :被投公司 ?actor .
                } UNION {
                    ?relation :关系起点 ?actor ; :关系终点 ?company .
                }
            }
            """,
            initBindings={"agency": AGENCY_ROLE},
        )

        seen = set()
        for record, company, actor, relation in rows:
            actor_name = graph.value(actor, RISK["名称"])
            if actor_name is None:
                continue
            # 同一实体两个 IRI 的情况：名称相同就当自指，跳过。
            company_name = graph.value(company, RISK["名称"])
            if company_name is not None and str(company_name) == str(actor_name):
                continue
            names = {str(kind).rsplit("#", 1)[-1] for kind in graph.objects(relation, RDF.type)}
            matched = names & ALLOWED_RELATIONS
            if not matched:
                continue
            relation_name = sorted(matched)[0]
            key = (str(record), str(actor))
            if key in seen:
                continue
            seen.add(key)
            if relation_name in CONSOLIDATED:
                severity, kind = "低", "内部交易"
            elif relation_name in HIGH_RELATIONS:
                severity, kind = "高", "关联方交易"
            else:
                severity, kind = "中", "关联方交易"
            record_name = str(graph.value(record, RISK["记录名称"]) or str(record).rsplit("#", 1)[-1])
            signals.append(
                Signal(
                    rule=self.id,
                    entity=str(company),
                    severity=severity,
                    kind=kind,
                    message=(
                        f"{record_name} 的参与方 {actor_name} "
                        f"与该公司存在「{relation_name}」关系"
                    ),
                    refs=[str(record)],
                )
            )
        return signals
