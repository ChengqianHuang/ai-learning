"""实体对齐：按关系分组找名称候选，人工确认后写等价断言。

不做自动合并。实测这批数据上字符串相似度会大量误报：
「中国移动通信有限公司」与「中国移动通信集团有限公司」归一化后完全相同，
却是母子公司；「中国建筑第二/三/六工程局」彼此相似度 0.88，是不同法人。

所以流程是：缩小候选 -> 进队列 -> 人工决定 -> 写 :同一主体。
"""
from __future__ import annotations

import json
from collections import defaultdict
from datetime import date, datetime
from difflib import SequenceMatcher
from itertools import combinations
from pathlib import Path

from rdflib import RDF, XSD, Literal

from core.ontology import RISK

BASE = Path(__file__).resolve().parents[1]
QUEUE_FILE = BASE / "data" / "alignment" / "queue.jsonl"
ACCEPTED_FILE = BASE / "data" / "alignment" / "accepted.ttl"
DECISIONS_FILE = BASE / "data" / "alignment" / "decisions.jsonl"

DIGITS = {
    "一": "1", "二": "2", "三": "3", "四": "4", "五": "5",
    "六": "6", "七": "7", "八": "8", "九": "9", "十": "10",
}
SUFFIXES = ["股份有限公司", "有限责任公司", "有限公司"]

RELATION_PROPS = ("持股人", "被投公司", "关系起点", "关系终点")

# 低于这个分不进入候选，人工队列里也不该出现。
THRESHOLD = 0.4


def normalize(text):
    """只去公司后缀、汉字数字、空白。

    故意不删「集团」：那会让中国移动集团与中国移动有限公司变成同一条。
    """
    value = text.strip()
    for suffix in SUFFIXES:
        value = value.replace(suffix, "")
    for cn, num in DIGITS.items():
        value = value.replace(cn, num)
    return value.replace("第", "").replace(" ", "")


def _name(graph, node):
    label = graph.value(node, RISK["名称"]) or graph.value(node, RISK["记录名称"])
    return str(label) if label is not None else None


def groups(graph):
    """按样本公司分组，并记录每个成员的角色。

    限定在有共同关联主体的范围两两比较：全量比较在 262 个节点上会产出 699 对，
    噪音淹没有效信号。
    """
    roles = defaultdict(dict)
    queries = (
        ("shareholder", """
            SELECT ?company ?other WHERE { ?rel a :披露持股 ; :持股人 ?other ; :被投公司 ?company }
        """),
        ("subsidiary", """
            SELECT ?company ?other WHERE { ?rel a :纳入合并 ; :持股人 ?company ; :被投公司 ?other }
        """),
        ("controller", """
            SELECT ?company ?other WHERE {
                ?rel a ?kind ; :关系起点 ?other ; :关系终点 ?company .
                FILTER(?kind IN (:控股股东, :实际控制人))
            }
        """),
        ("counterparty", """
            SELECT ?company ?other WHERE {
                ?record :所属样本公司 ?company ;
                    :参与角色集 ?role .
                ?role :角色主体 ?other ; :角色名称 ?role_name .
                FILTER(?role_name != "披露所列机关")
                FILTER(?other != ?company)
            }
        """),
    )
    for role, query in queries:
        for company, other in graph.query(query):
            roles[str(company)].setdefault(str(other), role)
    return roles


def candidates(graph, threshold=THRESHOLD):
    found = []
    for company, members in groups(graph).items():
        items = []
        for iri, role in members.items():
            label = _name(graph, _uri(iri))
            if label:
                items.append((iri, role, label, normalize(label)))
        for (a_id, a_role, a_name, a_key), (b_id, b_role, b_name, b_key) in combinations(items, 2):
            if a_key == b_key:
                score = 1.0
            else:
                score = SequenceMatcher(None, a_key, b_key).ratio()
            if score < threshold:
                continue
            # 交易对手恰是子公司或股东，本身就可疑，即使名称分不高也优先看。
            hint = "counterparty_vs_member" if "counterparty" in (a_role, b_role) and (
                a_role != b_role
            ) else None
            found.append(
                {
                    "company": company,
                    "a": a_id,
                    "a_name": a_name,
                    "a_role": a_role,
                    "b": b_id,
                    "b_name": b_name,
                    "b_role": b_role,
                    "score": round(score, 3),
                    "hint": hint,
                }
            )
    found.sort(key=lambda item: (item["hint"] is None, -item["score"]))
    return found


def _uri(value):
    from rdflib import URIRef

    if str(value).startswith("http"):
        return URIRef(value)
    return RISK[str(value)]


def enqueue(items):
    if not items:
        return 0
    QUEUE_FILE.parent.mkdir(parents=True, exist_ok=True)
    existing = {item["a"] + "|" + item["b"] for item in queue()}
    written = 0
    with QUEUE_FILE.open("a", encoding="utf-8") as handle:
        for item in items:
            key = item["a"] + "|" + item["b"]
            if key in existing:
                continue
            record = {"id": f"ALN-{written + len(existing) + 1:04d}", **item, "status": "pending"}
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
            written += 1
    return written


def queue():
    if not QUEUE_FILE.exists():
        return []
    return [
        json.loads(line)
        for line in QUEUE_FILE.read_text(encoding="utf-8").splitlines()
        if line.strip()
    ]


def decisions():
    """人工处理记录：id -> {status, ts}。旁路文件，不改队列原始内容。"""
    if not DECISIONS_FILE.exists():
        return {}
    result = {}
    for line in DECISIONS_FILE.read_text(encoding="utf-8").splitlines():
        if not line.strip():
            continue
        item = json.loads(line)
        result[item["id"]] = item
    return result


def mark(pair_id, status, reviewer="analyst"):
    if status not in ("accepted", "rejected"):
        raise ValueError(f"不支持的状态 {status}")
    DECISIONS_FILE.parent.mkdir(parents=True, exist_ok=True)
    record = {
        "id": pair_id,
        "status": status,
        "reviewer": reviewer,
        "ts": datetime.now().isoformat(timespec="seconds"),
    }
    with DECISIONS_FILE.open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(record, ensure_ascii=False) + "\n")
    return record


def pending():
    """待处理候选，带已决标记。"""
    done = decisions()
    items = []
    for item in queue():
        decision = done.get(item["id"])
        items.append({**item, "status": decision["status"] if decision else "pending"})
    return items


def accept(pair_id, reviewer="analyst", reason="人工确认同一主体"):
    items = queue()
    target = next((item for item in items if item["id"] == pair_id), None)
    if target is None:
        raise ValueError(f"队列里没有 {pair_id}")

    ACCEPTED_FILE.parent.mkdir(parents=True, exist_ok=True)
    header = (
        "@prefix : <http://example.org/risk#> .\n"
        "@prefix xsd: <http://www.w3.org/2001/XMLSchema#> .\n\n"
    )
    triple = (
        f"<{target['a']}> :同一主体 <{target['b']}> ;\n"
        f'    :确认人 "{reviewer}" ;\n'
        f'    :确认日期 "{date.today().isoformat()}"^^xsd:date ;\n'
        f'    :对齐依据 "{reason}" .\n\n'
    )
    with ACCEPTED_FILE.open("a", encoding="utf-8") as handle:
        handle.write(header + triple)
    return target


def apply_merges(graph):
    """把已确认的等价关系合到右节点：右节点继承左节点的类型和关系。

    写的是 <左> :同一主体 <右>，左通常是有完整关系的那个（比如子公司节点），
    右是只在凭证里出现过的名字（比如交易对手）。合并后右节点能查到左节点的
    股权、治理关系，规则才看得见。
    """
    if not ACCEPTED_FILE.exists():
        return 0
    accepted = graph.__class__()
    accepted.parse(ACCEPTED_FILE, format="turtle", publicID="http://example.org/risk#")

    merged = 0
    for left, right in accepted.subject_objects(RISK["同一主体"]):
        graph.add((left, RDF.type, RISK["同一主体"]))
        graph.add((left, RISK["同一主体"], right))
        for prop in RELATION_PROPS:
            for value in graph.objects(left, RISK[prop]):
                graph.add((right, RISK[prop], value))
            for subject in graph.subjects(RISK[prop], left):
                graph.add((subject, RISK[prop], right))
        merged += 1
    return merged
