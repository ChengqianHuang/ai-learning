"""新浪财经数据源：真实行情与三张报表。

只做取数，不碰图谱。写图在 core/ingest.py，数据源之间不共享写逻辑。

每张报表一次请求，三张表共三次。接口按报告期倒序返回，取最新一期即可。
"""
from __future__ import annotations

from dataclasses import dataclass

NAME = "新浪财经"

# 报表名、列名、单位。列名直接用新浪返回的中文列，不做二次映射，
# 免得本体和接口各起一套名字。
METRIC_SPECS = (
    ("资产负债表", "货币资金", "元"),
    ("资产负债表", "应收账款", "元"),
    ("资产负债表", "存货", "元"),
    ("资产负债表", "资产总计", "元"),
    ("资产负债表", "负债合计", "元"),
    ("资产负债表", "归属于母公司股东权益合计", "元"),
    ("利润表", "营业收入", "元"),
    ("利润表", "营业成本", "元"),
    ("利润表", "净利润", "元"),
    ("现金流量表", "经营活动产生的现金流量净额", "元"),
)

STATEMENTS = tuple(dict.fromkeys(spec[0] for spec in METRIC_SPECS))


@dataclass
class Metric:
    name: str
    value: float
    unit: str
    period: str
    statement: str
    source: str
    row: int

    def as_dict(self):
        return {
            "name": self.name,
            "value": self.value,
            "unit": self.unit,
            "period": self.period,
            "statement": self.statement,
            "source": self.source,
        }


class SinaMetrics:
    """只取最新一期。历史多期留给后续增量，避免一次抓 77 期把图撑爆。"""

    name = NAME

    def fetch(self, code: str, period: str | None = None) -> list[Metric]:
        import warnings

        import akshare as ak

        warnings.filterwarnings("ignore")
        symbol = code if code.startswith(("sh", "sz")) else f"sh{code}"
        frames = {}
        for statement in STATEMENTS:
            frames[statement] = ak.stock_financial_report_sina(symbol=symbol, indicator=statement)

        metrics = []
        for statement, column, unit in METRIC_SPECS:
            frame = frames[statement]
            if column not in frame.columns:
                continue
            if period:
                rows = frame.index[frame["报告日"].astype(str) == period]
                if len(rows) == 0:
                    continue
                row = rows[0]
            else:
                row = frame.index[0]
            raw = frame.at[row, column]
            if raw is None or raw == "":
                continue
            metrics.append(
                Metric(
                    name=column,
                    value=float(raw),
                    unit=unit,
                    period=_period(frame.at[row, "报告日"]),
                    statement=statement,
                    source=NAME,
                    row=int(row) if isinstance(row, int) else 0,
                )
            )
        return metrics


def _period(value) -> str:
    text = str(value)
    if len(text) == 8 and text.isdigit():
        return f"{text[:4]}-{text[4:6]}-{text[6:]}"
    return text
