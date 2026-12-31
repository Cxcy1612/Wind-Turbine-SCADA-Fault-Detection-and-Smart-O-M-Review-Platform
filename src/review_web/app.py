"""本机同源只读 API，禁止通过请求切换数据源或模型。"""
from typing import Annotated, Literal
from contextlib import asynccontextmanager
import hashlib
from time import perf_counter
from ..agent.governance import entered_at
import re
import secrets
from fastapi import FastAPI, HTTPException, Query, Request
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field, StrictInt, field_validator
from starlette.middleware.trustedhost import TrustedHostMiddleware

from ..paths import PROJECT
from ..evidence.validators import EvidenceError
from .catalog import Archive, summary
from .chat import MODE, InvalidQuestion, Sessions, validate_query
from .examples import Examples

Id = Annotated[str, Field(pattern=r"^[1-9][0-9]{0,17}$")]


class Filters(BaseModel):
    model_config = ConfigDict(extra="forbid")
    farm_id: str | None = Field(default=None, pattern=r"^[a-zA-Z0-9_-]{1,32}$")
    asset_id: Id | None = None
    event_id: Id | None = None
    fusion_status: Literal["review_required", "normal", "anomaly"] | None = None
    model_conflict: Literal["true", "false"] | None = None
    page: int = Field(default=1, ge=1, le=100000)
    page_size: int = Field(default=8, ge=1, le=100)


class Question(BaseModel):
    model_config = ConfigDict(extra="forbid")
    event_id: Annotated[StrictInt, Field(ge=1, lt=10**18)] | Id
    query: str = Field(min_length=1, max_length=1800)
    session_id: str = Field(pattern=r"^[a-zA-Z0-9_-]{1,96}$")

    @field_validator("query")
    @classmethod
    def nonblank(cls, text):
        if not text.strip():
            raise ValueError
        return text.strip()


def create_app(*, example=False, root=None, state_dir=None):
    runtime = None
    if not example:
        from .jobs_api import Runtime, job_routes
        from ..scada.service import Problem
        runtime = Runtime(root, state_dir)

    @asynccontextmanager
    async def lifespan(_app):
        if runtime:
            runtime.runner.start()
            runtime.runs.recover()
        try:
            yield
        finally:
            if runtime:
                runtime.runner.close()

    app = FastAPI(docs_url=None, redoc_url=None, openapi_url=None, lifespan=lifespan)
    app.state.runtime = runtime
    app.add_middleware(TrustedHostMiddleware, allowed_hosts=["127.0.0.1", "localhost", "testserver"])
    store = Examples() if example else Archive(root)
    sessions = Sessions()
    meta = dict(source=store.source, scope="historical_review",
                inference={"mode": "example_rules"} if example else MODE)

    def failure(code, detail):
        return JSONResponse(status_code=code, content={**meta, "detail": detail})

    @app.middleware("http")
    async def safe_response(request, call_next):
        # 本机演示凭据只交给浏览器。数据库及接口均不持有可直接重放的明文凭据。
        request.state.entered = perf_counter()
        issued = entered_at.set(request.state.entered)
        token = request.cookies.get("scada_identity", "")
        fresh = not re.fullmatch(r"[0-9a-f]{64}", token)
        if fresh:
            token = secrets.token_hex(32)
        request.state.user_id = hashlib.sha256(token.encode("ascii")).hexdigest()
        try:
            thread = request.headers.get("X-Thread-ID","")
            if runtime and thread.startswith("t_") and request.url.path.startswith(("/api/scada/", "/api/events", "/api/chat")):
                from starlette.concurrency import run_in_threadpool
                try:
                    info=await run_in_threadpool(runtime.store.session,request.state.user_id,thread)
                except Problem:
                    return JSONResponse(status_code=404,content={"detail":"会话不可用。"})
                if info["forecast_mode"]:
                    return JSONResponse(status_code=404,content={"detail":"预测会话不可使用历史档案。"})
            result = await call_next(request)
        except Exception:
            # 底层异常可能包含本机文件路径。既不回显堆栈，也不返回请求正文。
            result = failure(500, "读取或校验失败，请核对本机归档和运行环境后重试。")
        finally:
            entered_at.reset(issued)
        # Windows PowerShell 5.1 在未声明字符集时可能按单字节编码读 JSON。
        if result.headers.get("content-type") == "application/json":
            result.headers["Content-Type"] = "application/json; charset=utf-8"
        if fresh and not example:
            result.set_cookie("scada_identity", token, max_age=30*86400, httponly=True, samesite="strict")
        if not result.headers.get("content-type", "").startswith("text/event-stream"):
            result.headers["Cache-Control"] = "no-store"
        result.headers["X-Content-Type-Options"] = "nosniff"
        result.headers["Content-Security-Policy"] = "default-src 'self'; style-src 'self' 'unsafe-inline'; img-src 'self' data:; frame-ancestors 'none'"
        return result

    @app.exception_handler(RequestValidationError)
    async def bad_request(_request, _exc):
        return failure(422, "请求参数无效，请检查事件编号、机组、分页、问题和会话标识。")

    @app.exception_handler(EvidenceError)
    async def archive_error(_request, exc):
        if exc.code == "event_not_found" and exc.field == "fusion":
            return failure(404, "该事件不在当前风场的归档中。")
        return failure(503, "本地历史归档缺失或未通过一致性检查。请恢复归档，或显式使用 --example 启动合成示例。")

    @app.get("/api/health")
    def health():
        rows = store.rows()
        return dict(**meta, status="ok", summary=summary(rows),
                    farms=sorted({e["farm_id"] for e in rows}),
                    assets=sorted({e["asset_id"] for e in rows}, key=int))

    @app.get("/api/events")
    def events(filters: Annotated[Filters, Query()]):
        rows = store.rows()
        if filters.farm_id and not any(e["farm_id"] == filters.farm_id for e in rows):
            raise HTTPException(404, "此风场没有可用归档。")
        matches = [e for e in rows if
                   (not filters.farm_id or filters.farm_id == e["farm_id"]) and
                   (not filters.asset_id or filters.asset_id == e["asset_id"]) and
                   (not filters.event_id or int(filters.event_id) == e["event_id"]) and
                   (not filters.fusion_status or filters.fusion_status == e["fusion_status"]) and
                   (filters.model_conflict is None or (filters.model_conflict == "true") == e["model_conflict"])]
        start = (filters.page - 1) * filters.page_size
        return dict(**meta, total=len(matches), page=filters.page, page_size=filters.page_size,
                    items=matches[start:start + filters.page_size], summary=summary(rows))

    @app.get("/api/events/{event_id}")
    def event(event_id: Id):
        return dict(**meta, **store.detail(int(event_id)))

    @app.post("/api/chat")
    def chat(body: Question, request: Request):
        if runtime and body.session_id.startswith("t_"):
            from ..scada.storage import one
            with runtime.store.tx(False) as db:
                if one(db,"SELECT 1 FROM forecast_context WHERE thread_id=? UNION SELECT 1 FROM similar_sessions WHERE thread_id=? UNION SELECT 1 FROM review_sessions WHERE thread_id=?",(body.session_id,)*3):
                    return JSONResponse(status_code=404,content={"detail":"预测会话不可使用历史档案。"})
        number = int(body.event_id)
        item = store.detail(number)
        try:
            validate_query(number, body.query)
            reply = (store.reply(item, body.query) if example else
                     sessions.reply(item, body.query, request.state.user_id + "/" + body.session_id))
        except InvalidQuestion:
            return failure(422, "请只询问当前事件的检测证据或专业知识，不要包含其他事件编号或敏感内容。")
        except Exception:
            return failure(503, "本轮未取得可安全展示的校验报告，请换个问法或核对本地依赖后重试。")
        return dict(**meta, event_id=number, farm_id=item["farm_id"], asset_id=item["asset_id"], **reply)

    dist = PROJECT / "frontend" / "dist"
    if not example:
        from .scada_api import routes
        @app.exception_handler(Problem)
        async def problem(_request, exc):
            return JSONResponse(status_code=exc.status, content={"detail": str(exc)},
                                headers={"X-Reason-Code": exc.code})
        app.include_router(routes(runtime))
        app.include_router(job_routes(runtime))
        from .forecast_api import forecast_routes
        app.include_router(forecast_routes(runtime))
        from .similarity_api import similarity_routes
        app.include_router(similarity_routes(runtime))
        from .m5_api import routes as m5_routes
        app.include_router(m5_routes(runtime))
        from .operations import routes as operations
        app.include_router(operations(runtime))
    elif (dist / "legacy.html").is_file():
        # 旧版合成演示只能从原有显式参数进入，绝不作为 SCADA 工作台的后备数据。
        from fastapi.responses import FileResponse

        @app.get("/")
        def original_example():
            return FileResponse(dist / "legacy.html")
    if (dist / "index.html").is_file():
        app.mount("/", StaticFiles(directory=dist, html=True), name="review_ui")
    return app
