"""把调查结果写成报告。

规则：每条结论必须挂证据；找不到证据的事实不写进正文，只进「未验证事项」。
"""
from __future__ import annotations

import re
from datetime import date
from pathlib import Path

from rdflib import RDF, URIRef, Namespace

from rules.engine import collect

RISK = Namespace("http://example.org/risk#")
BASE = Path(__file__).resolve().parents[1]
OUTPUT = BASE / "data" / "reports"

SEVERITY_ORDER = {"高": 0, "中": 1, "低": 2}


class _Evidence:
    def __init__(self):
        self.index = {}
        self.rows = []

    def ref(self, items):
        if not items:
            return None
        first = items[0]
        key = (first["title"], first["position"], first["date"])
        if key not in self.index:
            self.index[key] = len(self.rows) + 1
            self.rows.append((self.index[key], first))
        return f"E{self.index[key]}"


def _name(graph, node):
    label = graph.value(node, RISK["名称"]) or graph.value(node, RISK["记录名称"])
    return str(label) if label is not None else str(node).rsplit("#", 1)[-1]


def _money(value):
    if value is None:
        return "金额未披露"
    if value >= 100_000_000:
        return f"{value / 100_000_000:.2f} 亿元"
    return f"{value / 10_000:.0f} 万元"


def _events(graph, entity):
    rows = graph.query(
        """
        SELECT ?record ?kind ?reason WHERE {
            ?record a ?kind ;
                :涉及主体 ?entity ;
                :事由 ?reason .
            FILTER(?kind IN (:诉讼, :行政处罚, :执行案件, :经营异常, :舆情事件))
        }
        """,
        initBindings={"entity": URIRef(entity)},
    )
    found = []
    for record, kind, reason in rows:
        amount = graph.value(record, RISK["涉案金额"])
        moment = graph.value(record, RISK["事件日期"])
        state = graph.value(record, RISK["事件状态"])
        reference = graph.value(record, RISK["公开文号"])
        name = graph.value(record, RISK["记录名称"])
        found.append(
            {
                "id": str(record),
                "kind": str(kind).rsplit("#", 1)[-1],
                "name": str(name) if name is not None else str(reason)[:40],
                "amount": float(amount) if amount is not None else None,
                "date": str(moment) if moment is not None else None,
                "state": str(state) if state is not None else None,
                "reference": str(reference) if reference is not None else None,
                "evidence": _evidence_of(graph, record),
            }
        )
    found.sort(key=lambda item: item["date"] or "0000")
    return found


def _evidence_of(graph, record):
    rows = graph.query(
        """
        SELECT ?title ?position ?date WHERE {
            ?record :来源 ?ev .
            ?ev :文档标题 ?title ; :文档位置 ?position ; :取得日期 ?date .
        }
        """,
        initBindings={"record": record},
    )
    return [
        {"title": str(t), "position": str(p), "date": str(d)} for t, p, d in rows
    ]


def _linked(graph, contract, relation_class):
    """沿逆向关系找挂在合同上的凭证。SPARQL 用简单模式，类型判断放 Python。"""
    for link in graph.subjects(RISK["关系终点"], contract):
        if (link, RDF.type, RISK[relation_class]) in graph:
            return graph.value(link, RISK["关系起点"])
    return None


def _chains(graph, entity):
    """合同 → 发票 / 物流，以及凭证金额是否对齐。"""
    rows = graph.query(
        """
        SELECT ?contract ?name WHERE {
            ?contract a :合同记录 ; :所属样本公司 ?entity ; :记录名称 ?name .
        }
        """,
        initBindings={"entity": URIRef(entity)},
    )
    chains = []
    for contract, name in rows:
        invoice = _linked(graph, contract, "发票对应合同")
        logistics = _linked(graph, contract, "履约对应合同")
        chains.append(
            {
                "name": str(name),
                "invoice": float(graph.value(invoice, RISK["金额"])) if invoice is not None and graph.value(invoice, RISK["金额"]) is not None else None,
                "logistics": float(graph.value(logistics, RISK["金额"])) if logistics is not None and graph.value(logistics, RISK["金额"]) is not None else None,
            }
        )
    return chains


def _doc_id(graph, entity):
    """从发行证券关系推年报文件名，形如 601668_2025。只有 A 股代码能对上。"""
    rows = graph.query(
        """
        SELECT ?security ?code ?market WHERE {
            ?rel a :发行证券 ;
                :关系起点 ?entity ;
                :关系终点 ?security .
            ?security :交易代码 ?code .
            OPTIONAL { ?security :市场代码 ?market }
        }
        """,
        initBindings={"entity": URIRef(entity)},
    )
    for security, code, market in rows:
        if market is None or str(market) in ("SSE", "SZSE"):
            return f"{code}_2025"
    return None


EXCERPT_QUERIES = (
    ("对外担保余额", "担保"),
    ("重大诉讼仲裁", "诉讼"),
    ("关联交易定价", "关联"),
)


def _excerpts(runtime, doc_id, limit=2):
    """语义检索会带进只沾了「余额」这类词的无关页，用关键词硬过滤兜一层。"""
    found = []
    for query, keyword in EXCERPT_QUERIES:
        for hit in runtime.retriever.search(query, top_k=limit + 2, doc_id=doc_id):
            if keyword not in hit["text"]:
                continue
            found.append({**hit, "query": query})
            if sum(1 for item in found if item["query"] == query) >= limit:
                break
    return found


def build(runtime, entity_id):
    graph = runtime.graph
    profile = runtime.store.profile(entity_id)
    if profile is None:
        raise ValueError(f"实体不存在：{entity_id}")

    evidence = _Evidence()
    signals = collect(graph, entity_id)
    signals.sort(key=lambda item: SEVERITY_ORDER.get(item["severity"], 9))
    events = _events(graph, entity_id)
    chains = _chains(graph, entity_id)

    for profile_section in ("holders", "investments", "officers"):
        for item in profile.get(profile_section, []):
            evidence.ref(item.get("evidence") or [])

    generated = date.today().isoformat()
    lines = [
        f"# {profile['name']} 风险调查报告",
        "",
        f"- 统一社会信用代码：{profile['code'] or '未披露'}",
        f"- 数据截面：2025-12-31",
        f"- 报告生成：{generated}",
        f"- 图谱来源：巨潮资讯、交易所、监管机构、裁判文书等公开披露",
        "",
        "## 一、结论",
        "",
    ]

    highs = [s for s in signals if s["severity"] == "高"]
    mids = [s for s in signals if s["severity"] == "中"]

    # 关联方交易一条凭证一条信号，报告里按对手方聚合，否则同一对手方会重复十次。
    parties = {}
    for signal in signals:
        if signal["rule"] != "party.related_transaction":
            continue
        match = re.search(r"参与方 (.+?) 与该公司存在「(.+?)」关系", signal["message"])
        if not match:
            continue
        key = (match.group(1), match.group(2))
        entry = parties.setdefault(
            key, {"count": 0, "severity": signal["severity"], "kind": signal["kind"]}
        )
        entry["count"] += 1
        if signal["severity"] == "高":
            entry["severity"] = "高"

    other_signals = [s for s in signals if s["rule"] != "party.related_transaction"]

    lines.append(
        f"共 {len(signals)} 条风险信号，其中高 {len(highs)} 条、中 {len(mids)} 条；"
        f"关联方 {len(parties)} 家，关联主体事件 {len(events)} 条，可追溯凭证链 {len(chains)} 组。"
    )
    if highs:
        lines.append("")
        lines.append("最需要关注的是高等级信号，都涉及关联方参与交易：")
        for signal in highs:
            lines.append(f"- {signal['message']}")

    lines += ["", "## 二、风险信号", ""]
    if other_signals:
        lines.append("| 等级 | 类型 | 描述 | 规则 |")
        lines.append("|---|---|---|---|")
        for signal in other_signals:
            lines.append(
                f"| {signal['severity']} | {signal['kind']} | {signal['message']} | `{signal['rule']}` |"
            )
    else:
        tail = "关联方交易见下一节。" if parties else "这不代表没有风险，只代表现有规则和数据没覆盖到。"
        lines.append(f"未触发凭证一致性、货款回收等规则。{tail}")

    lines += ["", "## 三、关联方交易", ""]
    if parties:
        lines.append("合并范围内的子公司属于内部交易，与合并范围外的关联交易分开列。")
        lines.append("")
        lines.append("| 对手方 | 关系 | 性质 | 等级 | 涉及凭证 |")
        lines.append("|---|---|---|---|---|")
        for (name, relation), entry in sorted(
            parties.items(), key=lambda item: (item[1]["severity"] != "高", -item[1]["count"])
        ):
            lines.append(
                f"| {name} | {relation} | {entry['kind']} | {entry['severity']} | {entry['count']} 条 |"
            )
    else:
        lines.append("未发现交易对手方与该公司存在股权或治理关系。")

    lines += ["", "## 四、诉讼、处罚与执行", ""]
    if events:
        lines.append("| 日期 | 类型 | 事项 | 金额 | 状态 | 文号 | 证据 |")
        lines.append("|---|---|---|---|---|---|---|")
        for item in events:
            ref = evidence.ref(item["evidence"])
            lines.append(
                f"| {item['date'] or '—'} | {item['kind']} | {item['name']} | "
                f"{_money(item['amount'])} | {item['state'] or '—'} | "
                f"{item['reference'] or '—'} | [{ref}] |"
            )
    else:
        lines.append("未查到与该主体直接相关的事件记录。")

    lines += ["", "## 五、交易凭证一致性", ""]
    if chains:
        for chain in chains:
            invoice = chain["invoice"]
            logistics = chain["logistics"]
            if invoice is None and logistics is None:
                lines.append(f"- {chain['name']}：合同未录金额，且未关联发票或物流，无法比对")
            elif invoice is not None and logistics is not None:
                gap = abs(invoice - logistics) / max(invoice, logistics) if max(invoice, logistics) else 0
                verdict = "一致" if gap <= 0.01 else f"差 {gap:.1%}"
                lines.append(
                    f"- {chain['name']}：发票 {_money(invoice)}、物流 {_money(logistics)}，差异 {verdict}"
                )
            else:
                lines.append(f"- {chain['name']}：仅一侧凭证可查，无法双向核对")
    else:
        lines.append("该主体没有可关联的合同、发票、物流凭证。")

    lines += ["", "## 六、股权与控制", ""]
    holders = profile.get("holders", [])[:5]
    if holders:
        lines.append("前五大披露股东：")
        for holder in holders:
            ref = evidence.ref(holder.get("evidence") or [])
            ratio = f"{holder['ratio']:.2%}" if holder.get("ratio") else "比例未披露"
            lines.append(f"- {holder['name']} {ratio} [{ref}]")
    else:
        lines.append("没有披露股东记录。")

    investments = profile.get("investments", [])
    lines.append("")
    lines.append(f"合并与对外投资 {len(investments)} 项，其中直接持股可查的见附录。")

    lines += ["", "## 七、原文摘录（年报正文）", ""]
    doc_id = _doc_id(graph, entity_id)
    if doc_id:
        for hit in _excerpts(runtime, doc_id):
            lines += [
                f"**{hit['query']}** · 第 {hit['page']} 页 · 相似度 {hit['score']:.2f}",
                "",
                f"> {hit['text'].replace(chr(10), ' ')[:220]}",
                "",
            ]
    else:
        lines.append("没有可对应的年报正文，检索层跳过。")

    lines += ["", "## 八、未验证事项", ""]
    pending = []
    if any(s["rule"] == "cash.missing_amount" for s in signals):
        pending.append("部分合同未录金额，发票与物流虽然对齐，但无法与合同原文逐项比对")
    if any("缺发生日期" in s["message"] for s in signals):
        pending.append("个别事件只有案号、没有确切日期")
    pending.append("工商全量、登记变更、分支机构、知识产权不在当前数据范围内")
    pending.append("关联方判定只覆盖股权与治理关系，未覆盖共同董事、共同地址等隐性关联")
    for item in pending:
        lines.append(f"- {item}")

    lines += ["", "## 九、建议动作", ""]
    if highs:
        lines += [
            "- 发起核查（中风险动作，需 reviewer 角色确认）：核实高等级关联交易的定价公允性",
            "- 标记风险（低风险动作，可自动执行）：在报告中固定本次结论",
        ]
    elif signals:
        lines += ["- 标记风险（低风险动作，可自动执行）"]
    else:
        lines.append("- 无需动作，但需人工确认数据覆盖是否完整")

    lines += ["", "## 附表：证据清单", ""]
    for number, row in evidence.rows:
        lines.append(f"[E{number}] {row['title']} · {row['position']} · 取得 {row['date']}")

    text = "\n".join(lines)
    return {
        "markdown": text,
        "stats": {
            "signals": len(signals),
            "high": len(highs),
            "events": len(events),
            "chains": len(chains),
            "evidence": len(evidence.rows),
        },
    }


def save(entity_id, markdown):
    OUTPUT.mkdir(parents=True, exist_ok=True)
    name = entity_id.rsplit("#", 1)[-1]
    path = OUTPUT / f"{name}.md"
    path.write_text(markdown, encoding="utf-8")
    return path
