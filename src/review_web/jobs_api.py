"""任务中心只允许本地历史计算。用户由 HttpOnly 随机凭据定位，线程由服务端签发。"""
from dataclasses import asdict
from typing import Annotated, Literal
from fastapi import APIRouter, Header, Request
from pydantic import BaseModel, ConfigDict, Field, model_validator

from ..agent.turns import Turns
from ..agent.governance import Fault
from ..scada.runs import AgentRuns
from ..paths import PROJECT
from ..scada.analysis import Rules
from ..scada.jobs import JobStore
from ..scada.readers import digest, timestamp
from ..scada.service import Catalog, Workspace, Problem
from ..scada.worker import Runner
from .scada_api import UID, TIME
from .job_stream import subscribe

ThreadID = Annotated[str, Header(alias="X-Thread-ID", pattern=r"^t_[0-9a-f]{32}$")]


class Strict(BaseModel):
    model_config = ConfigDict(extra="forbid", strict=True, allow_inf_nan=False)


class Submission(Strict):
    idempotency_key: str = Field(pattern=r"^[a-zA-Z0-9_-]{8,96}$")
    dataset_ids: list[UID] = Field(default_factory=list, max_length=128)
    farms: list[Literal["A","B","C"]] = Field(default_factory=list, max_length=3)
    start: TIME | None = None
    end: TIME | None = None
    reference_start: TIME | None = None
    reference_end: TIME | None = None
    bin_width: float = Field(default=.5, ge=.1, le=5)
    min_samples: int = Field(default=30, ge=2, le=50000)
    min_reference: float = Field(default=.01, ge=0, le=1000)
    min_total: float = Field(default=.01, ge=0, le=1000)
    consecutive: int = Field(default=6, ge=2, le=1000)

    @model_validator(mode="after")
    def validate_request(self):
        if bool(self.dataset_ids) == bool(self.farms):
            raise ValueError("select_files_or_farms")
        if bool(self.start) != bool(self.end) or bool(self.reference_start) != bool(self.reference_end):
            raise ValueError("incomplete_range")
        if (self.start or self.reference_start) and len(set(self.dataset_ids)) != 1:
            raise ValueError("independent_anonymous_axes")
        for name in ("start", "end", "reference_start", "reference_end"):
            if getattr(self, name):
                setattr(self, name, timestamp(getattr(self, name)).isoformat())
        if (self.start and self.start >= self.end) or (self.reference_start and
                (self.reference_start >= self.reference_end or self.start and self.reference_end > self.start)):
            raise ValueError("invalid_range")
        return self

    def parameters(self):
        return dict(dataset_ids=sorted(set(self.dataset_ids)), farms=sorted(set(self.farms)),
                    start=self.start, end=self.end, reference_start=self.reference_start,
                    reference_end=self.reference_end, rules=asdict(Rules(self.bin_width, self.min_samples,
                    self.min_reference, self.min_total, self.consecutive)))


class Control(Strict):
    revision: int | None = Field(default=None, ge=1)


class Runtime:
    def __init__(self, root=None, state_dir=None):
        folder = state_dir or (root or PROJECT)/".scada_cache"
        self.ws = (Workspace(Catalog(root, folder)) if root is not None else Workspace(log_dir=folder/"traces"))
        self.store = JobStore(folder/"tasks-v1.sqlite3")
        self.runner = Runner(self.store, self.ws.catalog)
        self.turns = Turns()
        self.runs = AgentRuns(self.store)

    def owner(self, request, thread):
        user = request.state.user_id
        session=self.store.session(user, thread)
        if session["forecast_mode"]:
            path=request.url.path
            prefix="/api/similarity/" if session["forecast_mode"]=="similarity" else "/api/forecast/"
            if session["forecast_mode"]=="review":
                prefix="/api/review/"
            if session["forecast_mode"] in ("profiles","virtual"):
                prefix="/api/m5/"
            if not (path.startswith(prefix) or
                    (path.startswith("/api/jobs/") and not path.endswith("/results")) or
                    (path=="/api/jobs" and request.method=="GET")):
                raise Problem("SCOPE_MISMATCH","预测会话与完整复盘隔离。",404)
        return user, thread

    def interactive(self, request, body, trace, handler, *, save=True):
        user = request.state.user_id
        # 兼容 M1 的 session_id。旧客户端的自选会话名只能在本机身份的命名空间里使用。
        alias = body.session_id
        minted = alias.startswith("t_") and len(alias)==34
        thread = alias if minted else "m1_" + digest([user, alias])
        owner = user, thread
        if minted and self.store.session(*owner)["forecast_mode"]:
            raise Problem("SCOPE_MISMATCH","该线程仅支持预测。",404)
        trace.user = user[:16]
        trace.at = trace.control.start = getattr(request.state,"entered",trace.at)
        trace.control.end = trace.at+trace.control.limits.seconds
        tracked = bool(getattr(body,"run_id",None))
        if tracked:
            self.store.session(*owner)
            self.runs.begin(owner,trace)
        try:
            with self.turns.enter(owner,trace.control) as waited:
                trace.control.check()
                trace.wait_ms = waited
                memory = self.store.session(user, thread, create=not minted)
                sid = digest([user, thread])
                trace.sid = sid[:16]
                req = body.model_copy(update={"session_id": sid})
                if hasattr(req, "evidence_id") and not req.evidence_id and memory["last_task"] == req.task_id:
                    # 指代只对已验证的同一次分析有效。ask 内仍需重新解析任务、数据版本和证据编号。
                    if any(w in req.query for w in ("刚才", "上一段", "这段", "这个片段", "它为什么")):
                        req = req.model_copy(update={"evidence_id": memory["reference"]})
                result = handler(req, trace)
                ref = getattr(req,"evidence_id",None)
                if tracked:
                    if not self.runs.finish(owner,trace,result,ref):
                        raise Fault("cancelled")
                elif save and not trace.control.stop:
                    self.store.remember(thread,result,ref)
                return result
        except Exception as exc:
            if tracked:self.runs.finish(owner,trace,error=exc)
            raise


def job_routes(rt):
    router = APIRouter(prefix="/api")
    store = rt.store

    @router.post("/threads")
    def thread(request: Request, existing: Annotated[str | None, Header(alias="X-Thread-ID")] = None):
        if existing is not None and (len(existing)!=34 or not existing.startswith("t_")):
            raise Problem("INVALID_THREAD", "会话编号无效。")
        record = store.session(request.state.user_id, existing)
        return dict(thread_id=record["thread_id"], user_id=record["user_id"][:12], identity="local_demo")

    @router.post("/jobs", status_code=202)
    def submit(request: Request, thread: ThreadID, body: Submission):
        owner = rt.owner(request, thread)
        with rt.turns.enter(owner):
            task, duplicate = store.submit(owner, body.idempotency_key, body.parameters(),
                                           rt.ws.catalog.scan().data_by_id)
            rt.runner.wake.set()
            return dict(task_id=task, duplicate=duplicate)

    @router.get("/jobs")
    def jobs(request: Request, thread: ThreadID):
        return dict(items=store.snapshot(rt.owner(request, thread)), capacity=rt.runner.capacity,
                    active=bool(rt.runner.thread and rt.runner.thread.is_alive()))

    @router.get("/jobs/{task}")
    def detail(task: str, request: Request, thread: ThreadID):
        return store.snapshot(rt.owner(request, thread), task)

    @router.get("/jobs/{task}/events")
    def events(task: str, request: Request, thread: ThreadID,
               last: Annotated[str | None, Header(alias="Last-Event-ID")] = None):
        return subscribe(store, rt.owner(request, thread), task, last)

    @router.get("/jobs/{task}/results")
    def results(task: str, request: Request, thread: ThreadID):
        return store.results(rt.owner(request, thread), task, rt.ws.catalog.scan().data_by_id)

    @router.post("/jobs/{task}/{action}")
    def change(task: str, action: Literal["cancel","retry","resume"], request: Request,
               thread: ThreadID, body: Control | None = None):
        owner = rt.owner(request, thread)
        with rt.turns.enter(owner):
            catalog = rt.ws.catalog.scan().data_by_id if action != "cancel" else None
            store.control(owner, task, action, body.revision if body else None, catalog)
            rt.runner.wake.set()
            return store.snapshot(owner, task)

    return router
