"""动作层：权限检查、确认要求、审批流转、执行留痕。

模型只能提议动作。流转分两种：

    低风险动作   execute → 直接落地，审批状态 approved
    需确认动作   execute → 落成待审批，返回票据；approve 后才落地

每次状态变化都写审计，无论通过与否。审批人由调用方传入，模型无权指定。
"""
from __future__ import annotations

import json
import uuid
from datetime import datetime
from pathlib import Path

from rdflib import RDF, Literal, URIRef

from core.graph_rdf import RISK, _uri

BASE = Path(__file__).resolve().parents[1]
AUDIT_DIR = BASE / "data" / "audit"
AUDIT_FILE = AUDIT_DIR / "audit.jsonl"

ACTION_TYPES = ("标记风险", "发起核查", "通知责任人", "请求复核")

STATUS_PENDING = "pending"
STATUS_APPROVED = "approved"
STATUS_DENIED = "denied"


class ActionStore:
    def __init__(self, graph):
        self.graph = graph
        self.definitions = self._load()

    def _load(self):
        names = ", ".join(f":{item}" for item in ACTION_TYPES)
        rows = self.graph.query(
            f"""
            SELECT ?node ?type ?name ?risk ?confirm ?roles ?reason WHERE {{
                ?node a ?type ;
                    :动作名称 ?name ;
                    :风险等级 ?risk ;
                    :需人工确认 ?confirm ;
                    :允许角色 ?roles .
                OPTIONAL {{ ?node :动作理由 ?reason }}
                FILTER(?type IN ({names}))
                # RDFS 闭包会把 boolean true 推成 decimal 1.00，这里只认原始布尔值。
                FILTER(STR(?confirm) = "true" || STR(?confirm) = "false")
            }}
            """
        )
        result = {}
        for node, atype, name, risk, confirm, roles, reason in rows:
            key = str(atype).rsplit("#", 1)[-1]
            result[key] = {
                "id": str(node),
                "name": str(name),
                "risk": str(risk),
                "needs_confirmation": str(confirm).strip().lower() == "true",
                "roles": [item.strip() for item in str(roles).split(",")],
                "reason": str(reason) if reason else "",
            }
        return result

    def available(self, role):
        return [
            {"action": key, **{k: v for k, v in definition.items() if k != "id"}}
            for key, definition in self.definitions.items()
            if role in definition["roles"]
        ]

    def execute(self, action, target, reason, role, confirmed):
        """模型调用入口。需确认的动作落成待审批，不直接执行。"""
        definition = self.definitions.get(action)
        if definition is None:
            return {"ok": False, "result": "denied", "error": f"未定义的动作 {action}"}
        if role not in definition["roles"]:
            self._audit(role, action, target, reason, "denied")
            return {"ok": False, "result": "denied", "error": f"角色 {role} 无权执行 {action}"}
        if definition["needs_confirmation"] and not confirmed:
            return self._propose(action, target, reason, role)
        return self._commit(action, target, reason, role, STATUS_APPROVED)

    def _propose(self, action, target, reason, role):
        ticket = URIRef(f"{RISK}动作_{uuid.uuid4().hex[:8]}")
        self._write(ticket, action, target, reason, role, STATUS_PENDING)
        self._audit(role, action, target, reason, "proposed")
        short = str(ticket).rsplit("#", 1)[-1]
        return {
            "ok": True,
            "result": STATUS_PENDING,
            "ticket": str(ticket),
            "message": f"{action} 已提交待审批（票据 {short}），可用 check_action_status 查回执",
        }

    def _commit(self, action, target, reason, role, status, approver=None):
        ticket = URIRef(f"{RISK}动作_{uuid.uuid4().hex[:8]}")
        self._write(ticket, action, target, reason, role, status, approver)
        self._audit(approver or role, action, target, reason, status)
        return {"ok": True, "result": status, "ticket": str(ticket)}

    def _write(self, node, action, target, reason, role, status, approver=None):
        stamp = datetime.now().isoformat(timespec="seconds")
        self.graph.add((node, RDF.type, RISK[action]))
        self.graph.add((node, RISK["目标实体"], _uri(target)))
        self.graph.add((node, RISK["动作理由"], Literal(reason)))
        self.graph.add((node, RISK["发起角色"], Literal(role)))
        self.graph.add((node, RISK["审批状态"], Literal(status)))
        self.graph.add((node, RISK["发起时间"], Literal(stamp)))
        if approver:
            self.graph.add((node, RISK["审批人"], Literal(approver)))
            self.graph.add((node, RISK["审批时间"], Literal(stamp)))

    def _decide(self, ticket, approver, status, note=""):
        current = self.status(ticket)
        if current is None:
            return {"ok": False, "error": f"票据不存在：{ticket}"}
        if current["status"] != STATUS_PENDING:
            return {"ok": False, "error": f"票据已是 {current['status']}，不能重复处理"}
        node = self._node(ticket)
        stamp = datetime.now().isoformat(timespec="seconds")
        self.graph.set((node, RISK["审批状态"], Literal(status)))
        self.graph.add((node, RISK["审批人"], Literal(approver)))
        self.graph.add((node, RISK["审批时间"], Literal(stamp)))
        if note:
            self.graph.add((node, RISK["审批备注"], Literal(note)))
        self._audit(approver, current["action"], current["target"], note or "人工审批", status)
        return {"ok": True, "result": status, "ticket": str(node)}

    def approve(self, ticket, approver, note=""):
        return self._decide(ticket, approver, STATUS_APPROVED, note)

    def reject(self, ticket, approver, note=""):
        return self._decide(ticket, approver, STATUS_DENIED, note)

    def status(self, ticket):
        node = self._node(ticket)
        value = self.graph.value(node, RISK["审批状态"])
        if value is None:
            return None
        kinds = [
            str(kind).rsplit("#", 1)[-1]
            for kind in self.graph.objects(node, RDF.type)
            if str(kind).rsplit("#", 1)[-1] in ACTION_TYPES
        ]
        return {
            "ticket": str(node),
            "status": str(value),
            "action": kinds[0] if kinds else None,
            "target": str(self.graph.value(node, RISK["目标实体"]) or "") or None,
            "reason": str(self.graph.value(node, RISK["动作理由"]) or "") or None,
            "approver": str(self.graph.value(node, RISK["审批人"]) or "") or None,
        }

    def pending(self):
        """SPARQL 里用中文常量做 FILTER 在 rdflib 上不稳，这里直接遍历，
        队列规模只有几条，Python 过滤更可靠。"""
        nodes = list(self.graph.subjects(RISK["审批状态"], Literal(STATUS_PENDING)))
        items = []
        for node in nodes:
            kinds = [
                str(kind).rsplit("#", 1)[-1]
                for kind in self.graph.objects(node, RDF.type)
                if str(kind).rsplit("#", 1)[-1] in ACTION_TYPES
            ]
            if not kinds:
                continue
            target = self.graph.value(node, RISK["目标实体"])
            target_name = self.graph.value(target, RISK["名称"]) if target is not None else None
            items.append(
                {
                    "ticket": str(node),
                    "action": kinds[0],
                    "target": str(target or ""),
                    "target_name": str(target_name) if target_name is not None else None,
                    "reason": str(self.graph.value(node, RISK["动作理由"]) or ""),
                    "role": str(self.graph.value(node, RISK["发起角色"]) or ""),
                    "created": str(self.graph.value(node, RISK["发起时间"]) or ""),
                }
            )
        items.sort(key=lambda item: item["created"])
        return items

    def _node(self, ticket):
        return ticket if isinstance(ticket, URIRef) else _uri(ticket)

    def _audit(self, actor, action, target, reason, result):
        AUDIT_DIR.mkdir(parents=True, exist_ok=True)
        record = {
            "ts": datetime.now().isoformat(timespec="seconds"),
            "actor": actor,
            "action": action,
            "target": target,
            "reason": reason,
            "result": result,
        }
        with AUDIT_FILE.open("a", encoding="utf-8") as handle:
            handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        return record

    def audit_tail(self, limit=5):
        if not AUDIT_FILE.exists():
            return []
        lines = AUDIT_FILE.read_text(encoding="utf-8").splitlines()[-limit:]
        return [json.loads(line) for line in lines if line.strip()]
