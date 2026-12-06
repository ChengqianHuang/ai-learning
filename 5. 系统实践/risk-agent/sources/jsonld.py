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
            graph.add((relation, RISK[prop], Literal(node[key], datatype=XSD.decimal)))

    # 披露持股的 shareholderRatio 同时写进通用口径，两种查询都能命中。
    if node.get("ownershipRatio") is not None:
        ratio = Literal(node["ownershipRatio"], datatype=XSD.decimal)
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
        # :涉及主体 的 domain 是 :事件，非事件记录写了会被 SHACL 误判。
        if mapped in ("诉讼", "行政处罚", "执行案件"):
            graph.add((iri, RISK["涉及主体"], owner))

    for key, prop in (
        ("recordDate", "记录日期"),
        ("observedOn", "观察日期"),
        ("periodEnd", "期末日期"),
    ):
        if node.get(key):
            graph.add((iri, RISK[prop], _date_literal(node[key])))

    event_date = node.get("recordDate")
    if event_date and mapped in ("诉讼", "行政处罚", "执行案件"):
        literal = _date_literal(event_date)
        if literal.datatype == XSD.date:
            graph.add((iri, RISK["事件日期"], literal))
    if node.get("dateRole"):
        graph.add((iri, RISK["日期语义"], Literal(node["dateRole"])))
    if node.get("publicReference"):
        graph.add((iri, RISK["公开文号"], Literal(node["publicReference"])))
    if node.get("status") and mapped in ("诉讼", "行政处罚", "执行案件"):
        graph.add((iri, RISK["事件状态"], Literal(node["status"])))

    if node.get("amount") is not None:
        amount = Literal(node["amount"], datatype=XSD.decimal)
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

    if node.get("source"):
        ev = _evidence(graph, cache, node["source"])
        if ev:
            graph.add((iri, RISK["来源"], ev))
            if event_date and mapped in ("诉讼", "行政处罚", "执行案件"):
                literal = _date_literal(event_date)
                if literal.datatype == XSD.date:
                    graph.add((iri, RISK["生效日期"], literal))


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

    path = Path(target)
    path.parent.mkdir(parents=True, exist_ok=True)
    graph.serialize(path, format="turtle")
    print(f"写入 {path}，{len(graph)} 条三元组")


if __name__ == "__main__":
    main()
