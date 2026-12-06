"""规则注册表。新增规则只需在这里登记。"""
from rules.consistency import (
    AmountConsistency,
    CounterpartyConsistency,
    MissingAmount,
    UnpaidRatio,
)
from rules.exposure import (
    GuaranteeExposure,
    NegativeOperatingCashflow,
    OrphanVoucher,
    RepeatOffense,
)
from rules.related_party import RelatedPartyTransaction

RULES = [
    MissingAmount(),
    AmountConsistency(),
    CounterpartyConsistency(),
    UnpaidRatio(),
    RelatedPartyTransaction(),
    RepeatOffense(),
    GuaranteeExposure(),
    OrphanVoucher(),
    NegativeOperatingCashflow(),
]
