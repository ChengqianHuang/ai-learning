# 规则引擎（P1）

规则实现 `Rule` 协议：`evaluate(graph) -> list[RiskSignal]`。

第一批规则：合同-订单-发票-物流四单一致性、担保金额占净资产比例、关联方交易定价偏离。
