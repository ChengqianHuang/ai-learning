"""风险调查工作台 HTTP 服务。

启动：
    .venv/bin/python -m interfaces.api
浏览器打开 http://127.0.0.1:8100
"""
import json
import threading
import time
from pathlib import Path
from queue import Queue

from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse, StreamingResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel
from rdflib import Namespace, URIRef

from core import alignment
from core.alignment import apply_merges
from core.env import load_env
from core.runtime import Runtime
from core.sessions import SessionStore
from core.trace import Trace
from agents.investigator import run as investigate
from agents.model_adapter import minimax_reply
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

MAX_TURNS = 14

# 模型 key 在 .env 里；CLI 加载了，HTTP 服务也要加载。
load_env()


class AskRequest(BaseModel):
    question: str


class NewSession(BaseModel):
    title: str = "新调查"


BASE = Path(__file__).resolve().parents[1]
DATA = BASE / "data/cninfo/2025/graph.ttl"
WEB = BASE / "interfaces" / "web"
RISK = Namespace("http://example.org/risk#")

app = FastAPI(title="企业风险情报 · 复核工作台", version="0.2.0")
runtime = Runtime([DATA])
sessions = SessionStore()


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


@app.get("/api/sessions")
def list_sessions():
    return {"items": sessions.list()}


@app.post("/api/sessions")
def create_session(payload: NewSession):
    session_id = sessions.create(payload.title)
    return {"id": session_id, "title": payload.title}


@app.get("/api/sessions/{session_id}")
def get_session(session_id: str):
    found = sessions.get(session_id)
    if found is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    return found


@app.post("/api/sessions/{session_id}/ask")
def ask(session_id: str, payload: AskRequest):
    """一轮调查，SSE 推送。事件：turn / tools / answer / done / error。

    模型调用是非流式的（整包返回），所以推的是事件级不是逐字。
    """
    session = sessions.get(session_id)
    if session is None:
        raise HTTPException(status_code=404, detail="会话不存在")
    question = (payload.question or "").strip()
    if not question:
        raise HTTPException(status_code=400, detail="问题不能为空")

    events: Queue = Queue()

    def put(event):
        events.put(event)

    def work():
        started = time.perf_counter()
        evidence = {}
        trace = Trace(question=question)
        try:
            answer = investigate(
                question,
                minimax_reply,
                runtime,
                evidence,
                MAX_TURNS,
                trace,
                on_event=put,
                history=[
                    {"question": item["question"], "answer": item["answer"]}
                    for item in session["turns"]
                ],
            )
            elapsed = int((time.perf_counter() - started) * 1000)
            sessions.add_turn(session_id, question, answer, trace.to_dict(), trace.tokens, elapsed, evidence)
            put(
                {
                    "type": "done",
                    "tokens": trace.tokens,
                    "ms": elapsed,
                    "steps": len(trace.steps),
                    "evidence": evidence,
                }
            )
        except Exception as error:  # 包括缺 key、模型超时、调查中止
            put({"type": "error", "message": f"{type(error).__name__}: {error}"})
        finally:
            events.put(None)

    threading.Thread(target=work, daemon=True).start()

    def stream():
        while True:
            event = events.get()
            if event is None:
                break
            yield f"data: {json.dumps(event, ensure_ascii=False)}\n\n"

    return StreamingResponse(stream(), media_type="text/event-stream")


@app.get("/")
def index():
    return FileResponse(WEB / "index.html")


app.mount("/static", StaticFiles(directory=WEB), name="static")


if __name__ == "__main__":
    import uvicorn

    uvicorn.run(app, host="127.0.0.1", port=8100)
