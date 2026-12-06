"""复核工作台 HTTP 服务。

启动：
    .venv/bin/python -m interfaces.api
浏览器打开 http://127.0.0.1:8100
"""
from pathlib import Path

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from rdflib import Namespace, URIRef

from core import alignment
from core.alignment import apply_merges
from core.runtime import Runtime
from agents.report import build as build_report
from rules import RULES
from rules.engine import run as run_rules


class ActionDecision(BaseModel):
    ticket: str
    decision: str
    note: str = ""


class ActionProposal(BaseModel):
    action: str
    target: str
    reason: str
    role: str = "reviewer"

BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data/cninfo/2025/graph.ttl"
WEB = BASE / "interfaces" / "web"
RISK = Namespace("http://example.org/risk#")

app = FastAPI(title="企业风险情报 · 复核工作台", version="0.1.0")
runtime = Runtime([DATA])


def _company_name(company_iri):
    node = runtime.graph.value(URIRef(company_iri), RISK["名称"])
    return str(node) if node is not None else company_iri.rsplit("#", 1)[-1]


@app.get("/api/stats")
def stats():
    items = alignment.pending()
    counts = {"pending": 0, "accepted": 0, "rejected": 0}
    for item in items:
        counts[item["status"]] += 1
    return {
        "total": len(items),
        **counts,
        "signals": len(runtime.signals),
        "companies": len({item["company"] for item in items}),
    }


@app.get("/api/queue")
def queue(status: str = "pending", company: str | None = None):
    items = alignment.pending()
    if status != "all":
        items = [item for item in items if item["status"] == status]
    if company:
        items = [item for item in items if item["company"] == company]
    return {
        "items": [
            {**item, "company_name": _company_name(item["company"])}
            for item in items
        ]
    }


@app.get("/api/companies")
def companies():
    seen = {}
    for item in alignment.pending():
        seen.setdefault(item["company"], _company_name(item["company"]))
    return [{"id": key, "name": value} for key, value in seen.items()]


@app.post("/api/queue/{pair_id}/accept")
def accept_pair(pair_id: str):
    try:
        target = alignment.accept(pair_id, reviewer="analyst", reason="人工确认同一主体")
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    alignment.mark(pair_id, "accepted")
    apply_merges(runtime.graph)
    runtime.signals = run_rules(runtime.graph, RULES)
    return {"ok": True, "pair": target}


@app.post("/api/queue/{pair_id}/reject")
def reject_pair(pair_id: str):
    alignment.mark(pair_id, "rejected")
    return {"ok": True}


@app.get("/api/signals")
def signals(entity: str | None = None):
    if entity:
        return {"items": [s.__dict__ for s in runtime.signals if s.entity == entity]}
    return {"items": [s.__dict__ for s in runtime.signals]}


@app.post("/api/actions/propose")
def propose_action(payload: ActionProposal):
    """外部系统也能发动作提议，不必绕模型。confirmed 固定 False，一律走审批。"""
    result = runtime.actions.execute(
        payload.action, payload.target, payload.reason, payload.role, False
    )
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result.get("error", "提议被拒"))
    return result


@app.get("/api/actions")
def pending_actions():
    """待审批的动作。票据是完整 IRI，放 body 里传，不放路径——# 会被浏览器截断。"""
    return {"items": runtime.actions.pending()}


@app.post("/api/actions/decide")
def decide_action(payload: ActionDecision):
    if payload.decision == "approve":
        result = runtime.actions.approve(payload.ticket, "reviewer", payload.note)
    elif payload.decision == "reject":
        result = runtime.actions.reject(payload.ticket, "reviewer", payload.note)
    else:
        raise HTTPException(status_code=400, detail="decision 只能是 approve 或 reject")
    if not result["ok"]:
        raise HTTPException(status_code=400, detail=result["error"])
    return result


@app.get("/api/report/{code}")
def report(code: str):
    try:
        result = build_report(runtime, str(RISK[code]))
    except ValueError as error:
        raise HTTPException(status_code=404, detail=str(error)) from error
    return {"markdown": result["markdown"], "stats": result["stats"]}


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/static", StaticFiles(directory=WEB), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8100)
