"""M3 只读工具。上下文由服务端绑定，不接受模型路径、信号列、目标值或任意区间。"""
from typing import Annotated, Literal
import json
from fastapi import APIRouter, Request
from fastapi.responses import StreamingResponse
from pydantic import Field

from ..scada import replay
from ..scada.forecast import plan_for
from ..scada.jobs import conflict
from ..scada.storage import missing
from .jobs_api import Strict,ThreadID
from .scada_api import UID,TIME

Key=Annotated[str,Field(pattern="^[0-9a-f]{32}$")]


class Mode(Strict):
    mode: Literal["blind","evaluation"]
    thread_id: str|None=Field(default=None,pattern="^t_[0-9a-f]{32}$")


class Submit(Strict):
    dataset_id: UID|None=None
    idempotency_key: Key


class Revision(Strict):
    revision: int=Field(ge=0)


class Window(Revision):
    task_id: Key
    dataset_id: UID
    t: TIME


class Consent(Revision):
    confirm: bool


class Ask(Revision):
    intent: Literal["method","forecast","score"]


def forecast_routes(rt):
    router=APIRouter(prefix="/api/forecast")
    store,cat=rt.store,rt.ws.catalog

    def require(request,thread,mode=None):
        owner=rt.owner(request,thread)
        with store.tx(False) as db:
            state=replay.context(db,owner)
        if mode and state["mode"]!=mode:
            raise missing()
        return owner,state

    @router.post("/session")
    def start(body:Mode,request:Request):
        user=request.state.user_id
        if body.thread_id:
            owner,state=require(request,body.thread_id,body.mode)
            # 重新进入盲页只能恢复冻结值。旧的揭晓行仍持久化，再次查看必须明确操作。
            if body.mode=="blind" and state["selection"]:
                with rt.turns.enter(owner),store.tx() as db:
                    state=replay.context(db,owner)
                    sel=json.loads(state["selection"])
                    if sel.pop("revealed",None):
                        db.exec_driver_sql("UPDATE forecast_context SET selection=? WHERE thread_id=?",
                                           (json.dumps(sel,ensure_ascii=False),owner[1]))
        else:
            owner=user,store.session(user)["thread_id"]
            with store.tx() as db:
                db.exec_driver_sql("INSERT INTO forecast_context(thread_id,mode) VALUES(?,?)",(owner[1],body.mode))
                state=replay.context(db,owner)
        return dict(thread_id=owner[1],mode=state["mode"],revision=state["revision"],selected=bool(state["selection"]))

    @router.get("/catalog")
    def catalog(request:Request,thread:ThreadID):
        require(request,thread)
        # 只发送固定的时间轴元数据，不得复用 M1 列表中的状态、覆盖率和档案。
        items=[]
        for d in cat.scan().data_by_id.values():
            p=plan_for(d)
            items.append(dict(dataset_id=d["dataset_id"],farm_id=d["farm_id"],asset_id=d["asset_id"],
                              start=d["start"],last=d["last"],evaluation_start=p["evaluation_start"],reason=p["reason"]))
        return dict(items=items)

    @router.post("/jobs",status_code=202)
    def submit(body:Submit,request:Request,thread:ThreadID):
        owner,state=require(request,thread)
        with rt.turns.enter(owner):
            data=cat.scan().data_by_id
            blind=state["mode"]=="blind"
            if blind and not body.dataset_id:
                raise missing()
            ids=[body.dataset_id] if body.dataset_id else sorted(k for k,d in data.items() if not plan_for(d)["reason"])
            if not ids or any(i not in data or plan_for(data[i])["reason"] for i in ids):
                raise missing()
            params=dict(mode="prepare" if blind else "evaluation",dataset_ids=ids,farms=[])
            task,dup=store.submit(owner,body.idempotency_key,params,data)
            rt.runner.wake.set()
            return dict(task_id=task,duplicate=dup)

    @router.post("/window")
    def window(body:Window,request:Request,thread:ThreadID):
        owner,_=require(request,thread,"blind")
        with rt.turns.enter(owner):
            return replay.select_window(store,cat,owner,body.task_id,body.dataset_id,body.t,body.revision)

    @router.get("/current")
    def current(request:Request,thread:ThreadID):
        owner,_=require(request,thread,"blind")
        with rt.turns.enter(owner):
            selection,_,_,rev=replay.selection(store,cat,owner)
            return dict(**selection,revision=rev)

    @router.post("/freeze")
    def freeze(body:Revision,request:Request,thread:ThreadID):
        owner,_=require(request,thread,"blind")
        with rt.turns.enter(owner):
            return replay.freeze(rt,owner,body.revision,request.state.entered)

    @router.get("/records/{ident}")
    def get_record(ident:Key,request:Request,thread:ThreadID):
        owner,_=require(request,thread,"blind")
        with rt.turns.enter(owner):
            return replay.frozen(rt,owner,ident)[0]

    @router.post("/records/{ident}/reveal")
    def reveal(ident:Key,body:Consent,request:Request,thread:ThreadID):
        owner,_=require(request,thread,"blind")
        if not body.confirm:
            raise conflict("请先确认揭晓。")
        with rt.turns.enter(owner):
            return replay.reveal(rt,owner,ident,body.revision,request.state.entered)

    @router.post("/records/{ident}/ask")
    def ask(ident:Key,body:Ask,request:Request,thread:ThreadID):
        # 隔离的本地助手，只允许已核验的固定意图。没有外部检索、历史任务或工具转发。
        owner,_=require(request,thread,"blind")
        with rt.turns.enter(owner):
            p,_=replay.frozen(rt,owner,ident,body.revision)
            text=p["explanation"]
            if body.intent=="forecast":
                text+=" "+"；".join(f"{r['horizon']} 分钟，基线 {r['baseline']:.6f}，"+
                    (f"Ridge {r['ridge']:.6f}" if r["ridge"] is not None else r["reason"]) for r in p["points"])
            if body.intent=="score":
                # 只有本次选区已显式揭晓才可见。再次选择同一个 T 也须重新点击。
                with store.tx(False) as db:
                    active=json.loads(replay.context(db,owner,body.revision)["selection"])
                    if not active.get("revealed"):
                        raise missing()
                    result=json.loads(replay.one(db,"SELECT payload FROM forecast_reveals WHERE forecast_id=?",(ident,))["payload"])
                def val(x):
                    return "无法评分" if x is None else f"{x:.6f}"
                text="；".join(f"{r['horizon']} 分钟绝对误差，基线 {val(r['baseline_ae'])}，Ridge {val(r['ridge_ae'])}"
                              for r in result["scores"])
            return dict(answer=text,forecast_id=ident,source="frozen_local",mode=body.intent)

    @router.get("/batches/{task}")
    def evaluate(task:Key,request:Request,thread:ThreadID):
        owner,_=require(request,thread,"evaluation")
        return replay.summary(rt,owner,task,request.state.entered)

    @router.get("/batches/{task}/ask")
    def explain(task:Key,request:Request,thread:ThreadID):
        owner,_=require(request,thread,"evaluation")
        sums=replay.summarize(replay.batch_items(rt,owner,task))["overall"]
        return dict(task_id=task,overall=sums,answer="；".join(
            f"{r['horizon']} 分钟，共同可评分 {r['common']}/{r['candidates']}，机组等权改善 "+
            (f"{r['macro']:.2%}" if r["macro"] is not None else "不可计算")+"，"+r["verdict"] for r in sums))

    @router.get("/batches/{task}/points")
    def points(task:Key,request:Request,thread:ThreadID):
        owner,_=require(request,thread,"evaluation")
        items=replay.batch_items(rt,owner,task)
        return StreamingResponse(replay.export_batch(store,items),media_type="text/csv",
            headers={"Content-Disposition":'attachment; filename="m3-'+task+'.csv"'})

    return router
