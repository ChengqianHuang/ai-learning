"""领域模块清单。新增领域只需在这里登记，内核不用改。

顺序只影响加载先后，本体之间靠同名 IRI 合并，不靠顺序。
"""

DOMAINS = [
    "core",
    "corporate",
    "governance",
    "market",
    "metric",
    "contract",
    "penalty",
]
