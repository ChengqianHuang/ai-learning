"""从公开接口从零建图。

数据来源只有两个：新浪的财务指标、东财的十大股东。
不碰任何本地样本或外部 JSON-LD——目标是验证「纯公开数据能撑起哪一部分能力」。

能撑起来的：主体、股权、财务指标、现金流规则。
撑不起来的：合同、发票、物流、处罚、诉讼。这些要企业内部数据或公告逐条解析。

用法：
    .venv/bin/python -m scripts.build_real_graph 601668 601088
"""
from __future__ import annotations

import sys
import time
from pathlib import Path

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from rdflib import RDF, XSD, Literal, Namespace, URIRef  # noqa: E402

from core.ingest import ingest_metrics  # noqa: E402
from core.ontology import load_tbox  # noqa: E402

RISK = Namespace("http://example.org/risk#")
OUTPUT = BASE / "data" / "real" / "graph.ttl"
SLEEP = 3


def _company_node(index):
    return RISK[f"real_C{index:02d}"]


def _evidence(graph, key, title, position):
    """每条外部数据都要有出处，否则报告里只能挂 [None]。"""
    from datetime import date

    node = URIRef(f"{RISK}证据_{abs(hash(key)) % 10**10}")
    graph.set((node, RDF.type, RISK["证据"]))
    graph.set((node, RISK["文档标题"], Literal(title)))
    graph.set((node, RISK["文档位置"], Literal(position)))
    graph.set((node, RISK["取得日期"], Literal(date.today().isoformat(), datatype=XSD.date)))
    return node


def _add_holders(graph, company, frame, period="2025-09-30"):
    """十大股东建成主体 + 股权关系。持股比例是百分数，存小数更稳。"""
    added = 0
    for _, row in frame.iterrows():
        name = str(row["股东名称"]).strip()
        rank = str(row["名次"])
        if not name:
            continue
        holder = URIRef(f"{RISK}holder_{abs(hash(name)) % 10**10}")
        graph.set((holder, RDF.type, RISK["主体"]))
        graph.set((holder, RISK["名称"], Literal(name)))

        relation = URIRef(f"{RISK}持股_{abs(hash(name + str(company))) % 10**10}")
        graph.set((relation, RDF.type, RISK["披露持股"]))
        graph.set((relation, RISK["持股人"], holder))
        graph.set((relation, RISK["被投公司"], company))
        graph.set(
            (
                relation,
                RISK["来源"],
                _evidence(
                    graph,
                    f"{company}|{name}",
                    "东方财富·十大流通股东",
                    f"{period} 第 {rank} 名",
                ),
            )
        )
        try:
            ratio = float(row["占总股本持股比例"])
        except (TypeError, ValueError):
            continue
        graph.set((relation, RISK["持股比例"], Literal(ratio / 100, datatype=XSD.decimal)))
        added += 1
    return added


def build(codes, quiet=False):
    import warnings

    import akshare as ak
    from sources.sina import SinaMetrics

    warnings.filterwarnings("ignore")
    graph = load_tbox()
    report = []
    for index, code in enumerate(codes, 1):
        company = _company_node(index)
        try:
            from sources.cninfo import CninfoSource

            name = CninfoSource(code).company_name()
        except Exception:
            name = code
        graph.set((company, RDF.type, RISK["主体"]))
        graph.set((company, RISK["名称"], Literal(name)))
        graph.set((company, RISK["股票代码"], Literal(code)))
        report.append({"code": code, "name": name, "holders": 0, "metrics": 0})

        try:
            frame = ak.stock_gdfx_top_10_em(symbol=f"sh{code}", date="20250930")
            report[-1]["holders"] = _add_holders(graph, company, frame)
        except Exception as error:
            report[-1]["error"] = f"股东：{type(error).__name__}"
        time.sleep(SLEEP)

        try:
            metrics = SinaMetrics().fetch(code)
            ingest_metrics(graph, str(company), metrics)
            report[-1]["metrics"] = len(metrics)
        except Exception as error:
            report[-1]["error"] = f"指标：{type(error).__name__}"
        time.sleep(SLEEP)

        if not quiet:
            print(f"  {code} {name}: 股东 {report[-1]['holders']} 个，指标 {report[-1]['metrics']} 条")

    OUTPUT.parent.mkdir(parents=True, exist_ok=True)
    graph.serialize(OUTPUT, format="turtle")
    return graph, report


if __name__ == "__main__":
    codes = sys.argv[1:] or ["601668"]
    print(f"抓取 {len(codes)} 家公司…")
    graph, report = build(codes)
    print(f"写入 {OUTPUT}，{len(graph)} 条三元组")
    for item in report:
        note = item.get("error", "")
        print(f"  {item['code']} {item['name']} 股东 {item['holders']} 指标 {item['metrics']} {note}")
