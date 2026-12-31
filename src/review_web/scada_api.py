"""只向 Web 暴露白名单参数，不能提交文件路径、模型配置、已有数值或原始会话状态。"""
import asyncio
from typing import Annotated,Literal
from fastapi import Header,APIRouter,HTTPException,Request
from fastapi.responses import Response
from pydantic import BaseModel,ConfigDict,Field,field_validator

from ..scada.service import Trace, Problem, SCAN, export
from ..scada.analysis import Rules
from ..agent.governance import Fault,REASONS,classify

UID=Annotated[str,Field(pattern=r"^[ABC]-[0-9]{1,18}$")]
ID=Annotated[str,Field(pattern=r"^(0|[1-9][0-9]{0,17})$")]
TIME=Annotated[str,Field(pattern=r"^[0-9]{4}-[0-9]{2}-[0-9]{2}T[0-9]{2}:[0-9]{2}(:[0-9]{2})?$")]


class Session(BaseModel):
    model_config=ConfigDict(extra="forbid",strict=True,allow_inf_nan=False)
    session_id: str=Field(pattern=r"^[a-zA-Z0-9_-]{8,96}$")


class Range(Session):
    farm_id: Literal["A","B","C"]
    asset_id: ID
    dataset_id: UID
    event_id: ID|None=None
    data_version: str=Field(pattern=r"^[a-f0-9]{64}$")
    mode: Literal["history"]="history"
    start: TIME
    end: TIME
    reference_start: TIME|None=None
    reference_end: TIME|None=None
    bin_width: float=Field(default=0.5,ge=0.1,le=5)
    min_samples: int=Field(default=30,ge=2,le=50000)
    min_reference: float=Field(default=0.01,ge=0,le=1000)
    min_total: float=Field(default=0.01,ge=0,le=1000)
    consecutive: int=Field(default=6,ge=2,le=1000)

    def rules(self):
        return Rules(self.bin_width,self.min_samples,self.min_reference,self.min_total,self.consecutive)


class ArchiveRequest(Session):
    farm_id: Literal["C"]
    event_id: ID


class Task(Session):
    task_id: str=Field(pattern=r"^[a-f0-9]{32}$")


class Chat(Task):
    run_id: str|None=Field(default=None,pattern=r"^[a-f0-9]{32}$")
    query: str=Field(min_length=1,max_length=1800)
    evidence_id: str|None=Field(default=None,pattern=r"^L[0-9]+-[a-f0-9]{12}$")

    @field_validator("query")
    @classmethod
    def valid(cls,text):
        from ..llm.context import INJECTION,PRIVATE
        if not text.strip() or INJECTION.search(text) or PRIVATE.search(text):
            raise ValueError
        return text.strip()


def routes(runtime):
    router=APIRouter(prefix="/api/scada")
    ws=runtime.ws

    def run(trace,operation):
        try:
            return operation()
        except Exception as exc:
            name=trace.actions[-1]["tool"] if trace.actions else "validate_scope"
            trace.control.stop=trace.control.stop or classify(exc)
            trace.finish(ws.log_dir,failure=name)
            if isinstance(exc,Problem):
                raise HTTPException(exc.status,exc.message,headers={"X-Reason-Code":exc.code}) from None
            if isinstance(exc,Fault):
                status={"tool_timeout":504,"time_budget":504,"cancelled":409,"source_changed":409,
                        "file_not_found":404,"tool_exception":503}.get(exc.code,422)
                raise HTTPException(status,REASONS.get(exc.code,"未取得有效结果"),headers={"X-Reason-Code":exc.code}) from None
            if isinstance(exc,ValueError):
                raise HTTPException(422,"请检查起止时间、采样步长和历史参照段，两段不能重叠。") from None
            raise HTTPException(503,"当前本地数据或运行依赖不可用，请刷新目录并检查归档。") from None

    @router.get("/datasets")
    def datasets():
        trace=Trace()
        def read():
            r=trace.call(ws.list_scada_datasets,SCAN,lambda d:d["summary"]["readable"],
                         sufficient=lambda d:d["availability"]!="unavailable")
            return dict(**r,trace=trace.finish(ws.log_dir))
        return run(trace,read)

    @router.get("/quality")
    def quality(dataset_id: UID):
        trace=Trace()
        def read():
            r=trace.call(ws.get_data_quality,dataset_id,lambda d:d["observed"],dataset_id)
            return dict(**r,trace=trace.finish(ws.log_dir))
        return run(trace,read)

    @router.post("/analysis")
    def analysis(req:Range, request:Request):
        t=Trace(req.session_id)
        return run(t,lambda:runtime.interactive(request,req,t,ws.analysis))

    @router.post("/history")
    def history(req:ArchiveRequest, request:Request):
        t=Trace(req.session_id)
        return run(t,lambda:runtime.interactive(request,req,t,ws.history))

    from .jobs_api import ThreadID
    from .job_stream import subscribe
    from ..scada.readers import digest

    @router.post("/runs",status_code=201)
    def reserve(req:Task,request:Request,thread:ThreadID):
        owner=runtime.owner(request,thread)
        if req.session_id!=thread:raise Problem("SCOPE_MISMATCH","当前会话不匹配。",404)
        ws.selection(req.model_copy(update={"session_id":digest(list(owner))}))
        return dict(run_id=runtime.runs.reserve(owner,req.task_id),task_id=req.task_id)

    @router.get("/runs/{run_id}")
    def snapshot(run_id:str,request:Request,thread:ThreadID):
        # 只取该用户、线程和运行的脱敏工具事件，不返回证据正文或历史提问。
        events,revision,terminal=runtime.runs.event_page(runtime.owner(request,thread),run_id,0)
        return dict(events=events,revision=revision,terminal=terminal)

    @router.get("/runs/{run_id}/events")
    def progress(run_id:str,request:Request,thread:ThreadID,
                 last:Annotated[str|None,Header(alias="Last-Event-ID")]=None):
        return subscribe(runtime.runs,runtime.owner(request,thread),run_id,last)

    @router.post("/runs/{run_id}/cancel")
    def stop(run_id:str,request:Request,thread:ThreadID):
        return runtime.runs.cancel(runtime.owner(request,thread),run_id)

    @router.post("/chat")
    async def chat(req:Chat, request:Request):
        t=Trace(req.session_id,req.task_id,run_id=req.run_id)
        def answer(scoped,trace):
            from ..scada.agent import ask
            return ask(ws,scoped,trace)
        # 只有问答 POST 的上游退出才取消计算。单独断开进度 SSE 可以随时补发。
        work=asyncio.create_task(asyncio.to_thread(run,t,lambda:runtime.interactive(request,req,t,answer)))
        try:
            while not work.done():
                await asyncio.wait([work],timeout=.10)
                if not work.done() and await request.is_disconnected():
                    t.control.cancel.set()
            return work.result()
        except asyncio.CancelledError:
            t.control.cancel.set()
            await asyncio.gather(work,return_exceptions=True)
            raise

    @router.post("/export/{fmt}")
    def download(req:Task,fmt:Literal["csv","json"],request:Request):
        trace=Trace(req.session_id,req.task_id)
        def deliver(req,trace):
            result,grid=ws.resolve(req)
            text=export(result,grid,fmt)
            trace.finish(ws.log_dir)
            return Response(("\ufeff" if fmt=="csv" else "")+text,
                            media_type="text/csv" if fmt=="csv" else "application/json",
                            headers={"Content-Disposition":f'attachment; filename="scada-{req.task_id[:12]}.{fmt}"'})
        return run(trace,lambda:runtime.interactive(request,req,trace,deliver,save=False))
    return router
