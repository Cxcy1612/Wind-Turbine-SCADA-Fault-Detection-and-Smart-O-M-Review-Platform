"""只读内网接口。Java 负责身份、审批和写库，Python 只访问既有证据与 Agent。"""
import hashlib
import json
import os
import secrets
import sys
from datetime import datetime
from threading import BoundedSemaphore
from uuid import uuid4

from .paths import AUDIT, PROJECT
from .agent import config  # 沿用项目已有的 .agent_deps
from .evidence.repository import Repository
from .evidence.validators import EvidenceError, check_public
from .context.context_builder import event_gaps
from .retrieval.evidence_gate import with_model

_web = PROJECT / "java-backend" / ".local" / "web-deps"
if _web.exists():
    sys.path.append(str(_web))

from fastapi import Depends, FastAPI, Header, HTTPException
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from pydantic import BaseModel, ConfigDict, Field


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid", str_strip_whitespace=True)
    query: str = Field(min_length=1, max_length=600)
    revision: str = Field(pattern="^[0-9a-f]{64}$")


def snapshot(repo: Repository, key: str) -> dict:
    """归档完整的历史证据，不外发原始标签和窗口结束后的告警明细。"""
    data = repo.event(key).evidence()
    end = datetime.fromisoformat(data["analysis_window"]["end"])
    stream = data["streaming_detection"]
    stream["episodes"] = [e for e in stream["episodes"] if datetime.fromisoformat(e["end_time"]) <= end]
    gaps = [g for g in event_gaps(key) if datetime.fromisoformat(g["next_time"]) <= end]
    gate = with_model({"status": "sufficient", "reasons": [], "requires_human_review": False},
                      data, gaps, "历史事件复核")
    data.update(time_gaps=gaps, gap_audit_available=(AUDIT / "time_gaps.csv").is_file(),
                model_conflict=gate["model_conflict"], scope="historical_review")
    check_public(data)
    encoded = json.dumps(data, sort_keys=True, ensure_ascii=False, allow_nan=False,
                         separators=(",", ":")).encode()
    return dict(data, revision=hashlib.sha256(encoded).hexdigest())


def analyze(event_id: int, body: Question, mode: str) -> dict:
    """每次独立的图与 thread，避免不同登录用户之间共享上下文。"""
    item = snapshot(Repository(), str(event_id))
    if item["revision"] != body.revision:
        raise HTTPException(409, "snapshot_changed")
    settings = config.AgentConfig(retrieval_mode="bm25")
    if mode == "rule":
        from .agent.graph import Workflow
        flow = Workflow(settings)
    else:
        from .agent.llm_graph import build_workflow
        from .llm.config import LLMConfig
        flow = build_workflow("llm_agent", config=settings,
                              llm=LLMConfig(provider=mode, allow_remote=mode == "deepseek",
                                            report_mode="structured"))
    state = flow.run(body.query, event_id, session_id=uuid4().hex)
    if state["execution_status"] != "completed" or state["event_id"] != str(event_id):
        raise HTTPException(422, "invalid_event_question")
    # 只允许事件级工具产出的报告绑定到工单。纯概念解释继续使用原 CLI。
    evidence = state["model_evidence"]
    if any(evidence.get(k) != item[k] for k in ("event_id", "farm_id", "asset_id", "analysis_window")):
        raise HTTPException(422, "missing_event_context")
    if any(key not in item or value != item[key] for key, value in evidence.items()
           if key != "evidence_source"):
        raise HTTPException(409, "evidence_changed")
    result = {
        "runId": state["run_id"], "eventId": event_id, "revision": body.revision,
        "fusion": item["fusion_result"]["integrated_final_status"],
        "mode": mode, "generation": state.get("generation", "rule"),
        "answer": state["final_answer"], "evidenceStatus": state["evidence_status"],
        # 公开证据检查禁止绝对路径，来源只暴露文献、章节与知识片段编号。
        "knowledgeSources": [{k: src.get(k) for k in ("doc_id", "chunk_id", "source", "section")}
                             for src in state["knowledge_sources"]],
        "stats": state["stats"],
        "latencyMs": round(state["latency_ms"], 2), "scope": "historical_review",
    }
    check_public(result)
    return result


def create_app(token: str, mode: str = "rule") -> FastAPI:
    if len(token) < 32 or not token.isascii():
        raise ValueError("请设置随机的服务间凭证 WIND_AI_TOKEN")
    if mode not in ("rule", "mock", "deepseek"):
        raise ValueError("未知的 AI 模式")
    if mode == "deepseek" and os.getenv("WIND_ALLOW_REMOTE") != "1":
        raise ValueError("远程模型默认关闭")
    slots = BoundedSemaphore(2)

    def authorize(authorization: str = Header("")):
        if not secrets.compare_digest(authorization.encode(), ("Bearer " + token).encode()):
            raise HTTPException(401, "unauthorized")

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, dependencies=[Depends(authorize)])

    @app.exception_handler(EvidenceError)
    async def data_error(_request, exc):
        return JSONResponse(status_code=404 if exc.code == "event_not_found" else 503,
                            content={"detail": "evidence_unavailable"})

    @app.exception_handler(RequestValidationError)
    async def input_error(_request, _exc):
        return JSONResponse(status_code=422, content={"detail": "invalid_request"})

    @app.get("/internal/v1/health")
    def health():
        return {"service": "wind-ai", "mode": mode, "scope": "historical_review"}

    @app.get("/internal/v1/events")
    def events():
        repo = Repository()
        return [snapshot(repo, e) for e in sorted(repo.index("fusion"), key=int)]

    @app.post("/internal/v1/events/{event_id}/analysis")
    def analysis(event_id: int, body: Question):
        if not slots.acquire(blocking=False):
            raise HTTPException(429, "busy")
        try:
            return analyze(event_id, body, mode)
        finally:
            slots.release()

    return app


if __name__ == "__main__":
    import uvicorn
    uvicorn.run(create_app(os.getenv("WIND_AI_TOKEN", ""), os.getenv("WIND_AI_MODE", "rule")),
                host="127.0.0.1", port=int(os.getenv("WIND_AI_PORT", "8091")),
                proxy_headers=False, access_log=False)
