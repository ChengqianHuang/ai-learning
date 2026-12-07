"""JSON-LD 数据集接入：把外部本体映射到本项目本体。

三张映射表集中维护：TYPE_MAP、PREDICATE_MAP、PROPERTY_MAP。
换数据集只改这三张表，转换流程不动。

映射原则：
- 标签降级为 rdfs:label，IRI 只由 ID 生成，避免同一实体两个 IRI
- 关系一律建成关系类实例，带时间、量化属性和证据
- 空值不生成三元组；"明确披露无控股股东"这类否定断言由 ControlStatus 承载
"""
from __future__ import annotations

import hashlib
import json
import re
import sys
from datetime import date
from pathlib import Path
from urllib.parse import unquote

from rdflib import RDF, XSD, Graph, Literal

BASE = Path(__file__).resolve().parents[1]
if str(BASE) not in sys.path:
    sys.path.insert(0, str(BASE))

from core.ontology import RISK

TYPE_MAP = {
    "ListedCompany": "上市公司",
    "Organization": "公司",
    "NomineeOrganization": "名义持有机构",
    "AnonymousShareholder": "匿名股东",
    "InvestmentAccount": "投资账户",
    "Person": "自然人",
    "Industry": "行业",
    "BusinessActivity": "业务活动",
    "Security": "证券",
    "Exchange": "交易所",
    "GovernmentAgency": "政府机构",
    "ControlStatus": "控制状态",
    "MetricObservation": "指标观测",
    "CorporateEvent": "企业事件",
    "PublicAuthority": "政府机构",
    "ContractRecord": "合同记录",
    "InvoiceEvidence": "发票记录",
    "LogisticsEvidence": "物流记录",
    "GuaranteeRecord": "担保",
    "LitigationRecord": "诉讼",
    "AdministrativePenalty": "行政处罚",
    "EnforcementRecord": "执行案件",
}

RECORD_KINDS = {
    "ContractRecord",
    "InvoiceEvidence",
    "LogisticsEvidence",
    "GuaranteeRecord",
    "LitigationRecord",
    "AdministrativePenalty",
    "EnforcementRecord",
    "PublicAuthority",
}

# 决定书里代表「受罚方」的角色词。来源用词不统一，这里收拢成一组，
# 原词仍然保留在 :角色名称 上。
PENALIZED_ROLES = ("被处罚人", "被处罚机构", "被处罚单位", "被告人", "被执行人")

# 三组日期语义词，各自落到不同属性。语义不在组里的只写 :事件日期。
DECIDED_ROLES = ("处罚决定日", "裁判日", "决定日", "判决日")
DISCLOSED_ROLES = ("公司披露日", "披露日")
EFFECTIVE_ROLES = ("生效日期", "生效日")

PREDICATE_MAP = {
    "reportedShareholderOf": "披露持股",
    "nomineeHoldsSharesIn": "名义持有",
    "indirectlyHoldsSharesIn": "间接持股",
    "consolidates": "纳入合并",
    "hasNonConsolidatedInterestIn": "非合并权益",
    "controllingShareholderOf": "控股股东",
    "actualControllerOf": "实际控制人",
    "legalRepresentativeOf": "法定代表人",
    "chairOf": "董事长",
    "hasControlStatus": "控制状态",
    "operatesInIndustry": "归属行业",
    "operatesBusiness": "经营业务",
    "issuesListedSecurity": "发行证券",
    "listedOn": "挂牌",
    "approvesCapitalContributionTo": "批准增资",
    "followsLitigation": "后续诉讼",
    "followsEnforcement": "后续执行",
    "invoicesForContract": "发票对应合同",
    "fulfillsContract": "履约对应合同",
    "documentsTransactionEvidence": "凭证佐证",
    "sameCommercialProcessAs": "同一商业过程",
}

EQUITY = {"披露持股", "名义持有", "间接持股", "纳入合并", "非合并权益"}
OFFICE = {"控股股东", "实际控制人", "法定代表人", "董事长"}

PROPERTY_MAP = {
    "label": "名称",
    "identifier": "统一社会信用代码",
    "englishName": "英文名称",
    "shortName": "别名",
    "registeredAddress": "注册地址",
    "website": "官网",
    "formation": "成立日期",
    "formationType": "成立口径",
    "code": "交易代码",
    "market": "市场代码",
    "securityClass": "证券类型",
    "registeredPlace": "注册地",
    "activity": "主营业务",
    "scope": "关系说明",
    "description": "事件事实",
    "eventType": "事件类型",
}

DATE_PROPS = {"formation", "asOf", "announcedOn", "announced_on"}


def _local(value):
    """节点引用：去掉 ex: 前缀和 # 片段，保留 node/ 这类路径。"""
    if isinstance(value, dict):
        value = value.get("@id") or value.get("@value") or ""
    text = str(value)
    if "#" in text:
        text = text.split("#")[-1]
    if text.startswith("ex:"):
        text = text.split(":", 1)[1]
    return text


def _predicate_name(value):
    """谓词可能写成 ex:xxx，也可能写成完整 IRI，统一取末段。"""
    name = _local(value)
    if name.startswith("http"):
        name = name.rstrip("/").split("/")[-1]
    return name


def _iri(node_id):
    return RISK[node_id.replace("/", "_")]


def _evidence(graph, cache, url):
    if not url:
        return None
    # URL 里含冒号和 #page=，不能走 _local 的截断逻辑。
    if isinstance(url, dict):
        url = url.get("@id")
    url = str(url)
    if url in cache:
        return cache[url]
    iri = RISK[f"证据_{hashlib.sha1(url.encode()).hexdigest()[:10]}"]
    document, _, page = url.partition("#page=")
    raw_name = document.rsplit("/", 1)[-1] or document
    # 维基文库等站点的文件名是 percent-encoded，解码后才是可读标题。
    title = unquote(raw_name)
    if len(title) > 48:
        title = title[:48] + "…"
    graph.add((iri, RDF.type, RISK["证据"]))
    graph.add((iri, RISK["文档标题"], Literal(title)))
    graph.add((iri, RISK["文档位置"], Literal(f"第 {page} 页" if page else "全文")))
    graph.add((iri, RISK["取得日期"], Literal(_doc_date(url), datatype=XSD.date)))
    graph.add((iri, RISK["来源链接"], Literal(url, datatype=XSD.anyURI)))
    cache[url] = iri
    return iri


def _doc_date(url):
    match = re.search(r"/(\d{4}-\d{2}-\d{2})/", url)
    return match.group(1) if match else date.today().isoformat()


def _value(v):
    if isinstance(v, dict):
        return v.get("@value")
    return v


def _date_literal(raw):
    """日期粒度不一致：完整日期用 xsd:date，只有年月/年份的按对应类型存。"""
    text = str(raw).strip()
    if re.fullmatch(r"\d{4}-\d{2}-\d{2}", text):
        return Literal(text, datatype=XSD.date)
    if re.fullmatch(r"\d{4}-\d{2}", text):
        return Literal(text, datatype=XSD.gYearMonth)
    if re.fullmatch(r"\d{4}", text):
        return Literal(text, datatype=XSD.gYear)
    return Literal(text)


def convert(dataset_path, target=None):
    data = json.loads(Path(dataset_path).read_text(encoding="utf-8"))
    # 不能写 target or Graph()：空图的 len 为 0，会被当成 falsy 丢掉。
    graph = target if target is not None else Graph()
    graph.bind("", RISK)
    cache = {}
    labels = {
        node["@id"]: node.get("label")
        for node in data["@graph"]
        if "label" in node
    }

    for node in data["@graph"]:
        kind = node.get("@type")
        if kind == "RelationshipStatement":
            continue
        iri = _iri(node["@id"])
        mapped = TYPE_MAP.get(kind)
        if mapped:
            graph.add((iri, RDF.type, RISK[mapped]))

        if kind == "MetricObservation":
            _metric(graph, node, iri, cache)
        elif kind == "CorporateEvent":
            _event(graph, node, iri, cache, labels)
        elif kind in RECORD_KINDS:
            _record(graph, node, iri, cache, kind)
        else:
            for key, value in node.items():
                if key in {"@id", "@type", "source", "registrationSource"}:
                    continue
                prop = PROPERTY_MAP.get(key)
                if prop and value is not None:
                    graph.add((iri, RISK[prop], Literal(_value(value))))
            source = node.get("source") or node.get("registrationSource")
            if source:
                ev = _evidence(graph, cache, source)
                if ev:
                    graph.add((iri, RISK["来源"], ev))

    for node in data["@graph"]:
        if node.get("@type") == "RelationshipStatement":
            _statement(graph, node, cache, labels)
        elif node.get("@type") == "RecordRelationship":
            _record_link(graph, node, cache)

    return graph


def _statement(graph, node, cache, labels):
    predicate = PREDICATE_MAP.get(_predicate_name(node.get("predicate")))
    if predicate is None:
        return
    relation = _iri(node["@id"])
    subject = _iri(_local(node.get("subject")))
    obj = _iri(_local(node.get("object")))

    graph.add((relation, RDF.type, RISK[predicate]))
    if predicate in EQUITY:
        graph.add((relation, RISK["持股人"], subject))
        graph.add((relation, RISK["被投公司"], obj))
    else:
        # 治理关系（控股股东、实际控制人、法定代表人、董事长）和业务关联
        # 都走通用两端。不用 :任职人，否则 pyshacl 会按 rdfs:domain 把它们误判成 :任职。
        graph.add((relation, RISK["关系起点"], subject))
        graph.add((relation, RISK["关系终点"], obj))

    for key, prop in (
        ("shares", "股数"),
        ("directOwnership", "直接比例"),
        ("indirectOwnership", "间接比例"),
        ("disclosedOwnership", "披露所有权"),
        ("votingRights", "表决权"),
    ):
        if key in node and node[key] is not None:
            graph.add((relation, RISK[prop], _decimal(node[key])))

    # 披露持股的 shareholderRatio 同时写进通用口径，两种查询都能命中。
    if node.get("ownershipRatio") is not None:
        ratio = _decimal(node["ownershipRatio"])
        graph.add((relation, RISK["持股比例"], ratio))
        graph.add((relation, RISK["占总股本比例"], ratio))

    if node.get("asOf"):
        graph.add((relation, RISK["观察日期"], Literal(node["asOf"], datatype=XSD.date)))
    if node.get("note"):
        graph.add((relation, RISK["关系说明"], Literal(node["note"])))
    if node.get("source"):
        ev = _evidence(graph, cache, node["source"])
        if ev:
            graph.add((relation, RISK["来源"], ev))


def _record(graph, node, iri, cache, kind):
    """业务记录：日期带语义、金额带语义、参与方带角色。"""
    mapped = TYPE_MAP[kind]
    graph.add((iri, RDF.type, RISK[mapped]))

    for key, prop in (
        ("label", "记录名称"),
        ("grain", "粒度"),
        ("subjectScope", "主体范围"),
        ("status", "记录状态"),
    ):
        if node.get(key) is not None:
            graph.add((iri, RISK[prop], Literal(node[key])))

    if node.get("description"):
        # 事件的描述用 :事由，其余记录用 :记录说明，避免被 :事件 的 domain 吸进去。
        prop = "事由" if mapped in ("诉讼", "行政处罚", "执行案件") else "记录说明"
        graph.add((iri, RISK[prop], Literal(node["description"])))

    sample = node.get("sampleCompany")
    if sample:
        owner = _iri(_local(sample))
        graph.add((iri, RISK["所属样本公司"], owner))
        # :涉及主体 不再取样本公司。决定书列的是哪家机构受罚，就写哪家；
        # 样本公司只是披露主体。两者混用会把总行、分行算成同一机构反复受罚。
        # 只有「确实没有受罚方角色」时才兜底到样本公司，并标记待核。
        has_penalized = any(
            item.get("role") in PENALIZED_ROLES for item in (node.get("actorRole") or [])
        )
        if mapped in ("诉讼", "行政处罚", "执行案件") and not has_penalized:
            graph.add((iri, RISK["涉及主体"], owner))
            graph.add((iri, RISK["归属待核"], Literal(True, datatype=XSD.boolean)))

    for key, prop in (
        ("recordDate", "记录日期"),
        ("observedOn", "观察日期"),
        ("periodEnd", "期末日期"),
    ):
        if node.get(key):
            graph.add((iri, RISK[prop], _date_literal(node[key])))

    event_date = node.get("recordDate")
    role = node.get("dateRole")
    if event_date and mapped in ("诉讼", "行政处罚", "执行案件"):
        literal = _date_literal(event_date)
        if literal.datatype == XSD.date:
            graph.add((iri, RISK["事件日期"], literal))
            # 按语义落到具体属性。披露日不能当决定日用，决定日也不能推定生效日。
            if role in DECIDED_ROLES:
                graph.add((iri, RISK["决定日期"], literal))
            elif role in DISCLOSED_ROLES:
                graph.add((iri, RISK["披露日期"], literal))
            elif role in EFFECTIVE_ROLES:
                graph.add((iri, RISK["生效日期"], literal))
    if role:
        graph.add((iri, RISK["日期语义"], Literal(role)))
    if node.get("publicReference"):
        graph.add((iri, RISK["公开文号"], Literal(node["publicReference"])))
    if node.get("status") and mapped in ("诉讼", "行政处罚", "执行案件"):
        graph.add((iri, RISK["事件状态"], Literal(node["status"])))

    if node.get("amount") is not None:
        amount = _decimal(node["amount"])
        graph.add((iri, RISK["金额"], amount))
        if mapped in ("诉讼", "行政处罚", "执行案件"):
            graph.add((iri, RISK["涉案金额"], amount))
        if mapped == "担保":
            graph.add((iri, RISK["担保金额"], amount))
    if node.get("currency"):
        graph.add((iri, RISK["币种"], Literal(node["currency"])))
    if node.get("amountKind"):
        graph.add((iri, RISK["金额类型"], Literal(node["amountKind"])))

    for index, item in enumerate(node.get("actorRole") or []):
        role_iri = RISK[f"角色_{node['@id'].replace('/', '_')}_{index}"]
        actor = _iri(_local(item["actor"]))
        graph.add((role_iri, RDF.type, RISK["参与角色"]))
        graph.add((role_iri, RISK["角色主体"], actor))
        graph.add((role_iri, RISK["角色名称"], Literal(item["role"])))
        graph.add((role_iri, RISK["所属记录"], iri))
        graph.add((iri, RISK["参与角色集"], role_iri))

        if mapped == "担保":
            if item["role"] in ("担保方", "担保人"):
                graph.add((iri, RISK["担保人"], actor))
            elif item["role"] in ("被担保方", "被担保人"):
                graph.add((iri, RISK["被担保人"], actor))

        # 受罚主体只认「被处罚人 / 被处罚机构」这类规范角色，保留来源原词在 :角色名称。
        # 一份决定挂多个受罚主体时各写一次，规则按决定 IRI 去重，不会重复计数。
        if mapped in ("行政处罚", "诉讼", "执行案件") and item["role"] in PENALIZED_ROLES:
            graph.add((iri, RISK["涉及主体"], actor))
            graph.add((iri, RISK["归属待核"], Literal(False, datatype=XSD.boolean)))

    if node.get("source"):
        ev = _evidence(graph, cache, node["source"])
        if ev:
            graph.add((iri, RISK["来源"], ev))


def link_branches(graph):
    """按名称前缀补 :分支机构 关系。

    源数据只给了组织名，没有隶属字段。总行全名是分行名的前缀，这是唯一可用的信号。
    单独一层关系，不冒充股权：报告里「公司关联处罚」靠它汇总，股权穿透仍然只看 :持股。
    """
    # 用显式类型而不是 :主体：后者靠 RDFS 闭包推出，序列化前图里还没有。
    # 样本公司是 :上市公司，分公司是 :公司，两个并列类，都得算。
    org_types = (RISK["公司"], RISK["上市公司"], RISK["主体"])
    named = [
        (str(graph.value(node, RISK["名称"])), node)
        for node in graph.subjects(RISK["名称"], None)
        if any((node, RDF.type, kind) in graph for kind in org_types)
    ]
    linked = 0
    for parent_name, parent in named:
        for child_name, child in named:
            if child == parent or not child_name.startswith(parent_name):
                continue
            if len(child_name) <= len(parent_name):
                continue
            if (child, RISK["分支机构"], parent) in graph:
                continue
            graph.add((child, RISK["分支机构"], parent))
            linked += 1
    return linked


def _decimal(value):
    """rdflib 用 Python 数值配 xsd:decimal 会生成 SHACL 判不过的字面量，
    必须走字符串构造。"""
    from decimal import Decimal

    return Literal(str(Decimal(str(value)).quantize(Decimal("0.01"))), datatype=XSD.decimal)


def _record_link(graph, node, cache):
    """凭证之间的时序、对应和同一商业过程关系。"""
    predicate = PREDICATE_MAP.get(_predicate_name(node.get("predicate")))
    if predicate is None:
        return
    link = _iri(node["@id"])
    graph.add((link, RDF.type, RISK[predicate]))
    graph.add((link, RISK["关系起点"], _iri(_local(node["subject"]))))
    graph.add((link, RISK["关系终点"], _iri(_local(node["object"]))))
    if node.get("source"):
        ev = _evidence(graph, cache, node["source"])
        if ev:
            graph.add((link, RISK["来源"], ev))


def _metric(graph, node, iri, cache):
    graph.add((iri, RDF.type, RISK["指标观测"]))
    subject = _iri(_local(node.get("subject")))
    graph.add((iri, RISK["指标主体"], subject))

    metric_name = node.get("metric")
    if metric_name:
        metric_iri = RISK[f"指标_{metric_name}"]
        graph.add((metric_iri, RDF.type, RISK["指标"]))
        graph.add((metric_iri, RISK["指标名称"], Literal(metric_name)))
        graph.add((iri, RISK["观测指标"], metric_iri))

    scope = node.get("scope")
    if scope:
        scope_iri = RISK[f"范围_{scope}"]
        graph.add((scope_iri, RDF.type, RISK["统计范围"]))
        graph.add((scope_iri, RISK["范围名称"], Literal(scope)))
        graph.add((iri, RISK["观测范围"], scope_iri))

    for key, prop, datatype in (
        ("value", "标准值", XSD.decimal),
        ("unit", "标准单位", None),
        ("originalValue", "原文数值", XSD.decimal),
        ("originalUnit", "原文单位", None),
        ("reportingYear", "报告年度", XSD.integer),
    ):
        if node.get(key) is not None:
            graph.add((iri, RISK[prop], Literal(node[key], datatype=datatype)))

    if node.get("asOf"):
        graph.add((iri, RISK["观察日期"], Literal(node["asOf"], datatype=XSD.date)))
    if node.get("source"):
        ev = _evidence(graph, cache, node["source"])
        if ev:
            graph.add((iri, RISK["来源"], ev))


def _event(graph, node, iri, cache, labels):
    graph.add((iri, RDF.type, RISK["企业事件"]))
    subject = _iri(_local(node.get("subject")))
    graph.add((iri, RISK["涉及主体"], subject))

    moment = node.get("asOf")
    if moment:
        graph.add((iri, RISK["事件日期"], Literal(moment, datatype=XSD.date)))
        graph.add((iri, RISK["决议日期"], Literal(moment, datatype=XSD.date)))
    if node.get("announcedOn"):
        graph.add((iri, RISK["公告日期"], Literal(node["announcedOn"], datatype=XSD.date)))
    if node.get("eventType"):
        graph.add((iri, RISK["事件类型"], Literal(node["eventType"])))
    description = node.get("description") or node.get("eventType") or "未描述事件"
    graph.add((iri, RISK["事由"], Literal(description)))
    graph.add((iri, RISK["事件事实"], Literal(description)))

    participant = node.get("participant")
    if participant:
        graph.add((iri, RISK["关系终点"], _iri(_local(participant))))
    if node.get("source"):
        ev = _evidence(graph, cache, node["source"])
        if ev:
            graph.add((iri, RISK["来源"], ev))


def main():
    import sys

    base = Path(__file__).resolve().parents[1]
    # 外部 JSON-LD 不在仓库里，要重建时显式传路径：
    #   python -m sources.jsonld /path/to/graph.jsonld
    sources = sys.argv[1:]
    if not sources:
        print("用法：python -m sources.jsonld <jsonld 文件> [更多文件]")
        return
    target = base / "data" / "cninfo" / "2025" / "graph.ttl"
    graph = Graph()
    for source in sources:
        if Path(source).is_file():
            convert(source, graph)
        else:
            print(f"跳过不存在的文件：{source}")

    linked = link_branches(graph)
    if linked:
        print(f"补分支机构关系 {linked} 条")

    from core.canonical import merge_by_reference

    merged = merge_by_reference(graph)
    if merged:
        print(f"同文号归一，合并 {merged} 个重复节点")

    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    graph.serialize(path, format="turtle")
    print(f"写入 {path}，{len(graph)} 条三元组")


if __name__ == "__main__":
    main()
