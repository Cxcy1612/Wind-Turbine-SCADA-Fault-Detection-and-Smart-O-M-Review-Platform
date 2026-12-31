"""相似检索专属会话。任务进度、撤销和恢复使用 M2 路由。"""
import csv
import json
from io import StringIO
from typing import Literal
from fastapi import APIRouter,Request,Response
from pydantic import Field
from .jobs_api import Strict,ThreadID
from .forecast_api import Key
from .scada_api import UID,TIME
from ..scada.storage import one,missing
from ..scada.jobs import owned,encode,conflict
from ..scada.replay import record
from ..scada.service import Trace,Problem,ACTIONS
from ..scada.forecast import plan_for,position,at
from ..scada.similarity import grid,values,describe_similarity
from ..retrieval.evidence_gate import check_windows


class Session(Strict):
    thread_id:str|None=Field(default=None,pattern="^t_[0-9a-f]{32}$")


class Query(Strict):
    dataset_id:UID
    hours:Literal[6,24]
    channels:Literal["power","both"]
    t:TIME
    idempotency_key:Key


class Chat(Strict):
    frozen:str=Field(pattern="^[0-9a-f]{64}$")
    query:str=Field(min_length=1,max_length=200)


def similarity_routes(rt):
    router=APIRouter(prefix="/api/similarity")
    store,cat=rt.store,rt.ws.catalog

    def require(request,thread):
        owner=rt.owner(request,thread)
        if store.session(*owner)["forecast_mode"]!="similarity":
            raise missing()
        return owner

    @router.post("/session")
    def session(request:Request,body:Session):
        if body.thread_id:
            user,thread=require(request,body.thread_id)
        else:
            user=request.state.user_id
            thread=store.session(user)["thread_id"]
            with store.tx() as db:
                db.exec_driver_sql("INSERT INTO similar_sessions(thread_id) VALUES(?)",(thread,))
        with store.tx(False) as db:
            active=one(db,"SELECT active_task FROM similar_sessions WHERE thread_id=?",(thread,))
        return dict(thread_id=thread,task_id=active["active_task"])

    @router.get("/catalog")
    def catalog(request:Request,thread:ThreadID):
        require(request,thread)
        return [dict(dataset_id=d["dataset_id"],farm=d["farm_id"],asset=d["asset_id"],
                     first=d["start"],last=d["last"],initial=plan_for(d)["evaluation_start"],
                     wind=d["schema"]["wind_verified"] and d["schema"]["wind"] in d["signals"])
                for d in cat.scan().data_by_id.values() if not plan_for(d)["reason"]]

    @router.get("/preview")
    def preview(request:Request,thread:ThreadID,dataset_id:UID,t:TIME):
        require(request,thread)
        d=cat.current_dataset(dataset_id)
        if not d: raise missing()
        plan=plan_for(d)
        try:
            end=position(plan,t)
        except ValueError:
            raise conflict("请选择文件内的十分钟采样格。") from None
        first=max(0,end+1-432)
        a=grid(d,cat.cache,end+1)[first:]
        return dict(first=at(plan,first),last=at(plan,end),power=values(a[:,0]))

    @router.post("/jobs",status_code=202)
    def submit(request:Request,thread:ThreadID,body:Query):
        owner=require(request,thread)
        with rt.turns.enter(owner):
            catalog=cat.scan().data_by_id
            if body.dataset_id not in catalog:raise missing()
            params=dict(mode="similarity",dataset_ids=[body.dataset_id],farms=[],
                        t=body.t,hours=body.hours,channels=body.channels)
            try:
                task,dup=store.submit(owner,body.idempotency_key,params,catalog)
            except ValueError:
                raise Problem("INVALID_RANGE","时间或信号不适用，请选择完整时长并对齐十分钟格。",422) from None
            rt.runner.wake.set()
            return dict(task_id=task,duplicate=dup)

    def read(owner,task):
        with store.tx(False) as db:
            job=owned(db,owner,task)
            row=one(db,"""SELECT f.spec,a.payload,t.detail,t.tool_ms,t.status,t.cache_hit
                FROM similar_sessions s JOIN job_files f ON f.task_id=s.active_task
                JOIN analysis_results a ON a.result_id=f.result_id AND f.cache_key=a.cache_key
                JOIN tool_runs t ON t.task_id=f.task_id AND t.run_id=? AND t.tool='search_similar_windows'
                WHERE s.thread_id=? AND s.active_task=? AND a.thread_id=s.thread_id
                AND f.status='completed' ORDER BY t.created DESC LIMIT 1""",(job["run_id"],owner[1],task))
            if not row or job["status"]!="completed":
                raise missing()
            follow=one(db,"SELECT * FROM similar_followups WHERE task_id=?",(task,))
        spec=json.loads(row["spec"])
        d=cat.current_dataset(spec["dataset_id"])
        try:
            if not d or describe_similarity(d,spec,store.algorithm)!=spec:
                raise ValueError()
        except ValueError:
            raise conflict("文件或算法版本变化，请重新检索。") from None
        r=json.loads(row["payload"])
        if not check_windows(r,spec) or (follow and follow["frozen"]!=r["frozen"]):
            raise conflict("片段证据已失效。")
        action=json.loads(row["detail"])
        action.update(tool=spec["tool"],action=ACTIONS[spec["tool"]],status="cached" if row["cache_hit"] else row["status"],
                      latency_ms=row["tool_ms"],evidence_ids=[m["evidence_id"] for m in r["matches"]])
        return d,r,action,json.loads(follow["payload"]) if follow else None

    @router.get("/{task}/result")
    def result(request:Request,thread:ThreadID,task:Key):
        owner=require(request,thread)
        with rt.turns.enter(owner):
            _,r,action,known=read(owner,task)
            return dict(**r,task_id=task,actions=[action]+(known["actions"] if known else []),
                        following=known["following"] if known else [])

    @router.post("/{task}/ask")
    def ask(request:Request,thread:ThreadID,task:Key,body:Chat):
        from ..scada.curve_agent import ask as invoke
        owner=require(request,thread)
        with rt.turns.enter(owner):
            d,r,action,known=read(owner,task)
            if r["frozen"]!=body.frozen:
                raise conflict("请先同步最近的检索。")
            trace=Trace(thread,task,started=request.state.entered)
            trace.user=owner[0][:16]
            trace.scope=r["scope"]
            output=invoke(question=body.query,result=r,trace=trace,cache=cat.cache,dataset=d,scope=r["scope"],
                          following=known["following"] if known else [])
            meta=trace.finish(rt.ws.log_dir,origin="local_curve_graph")
            if cat.current_dataset(d["dataset_id"])!=d:
                raise conflict("文件已变化。")
            with store.tx() as db:
                if not one(db,"SELECT 1 FROM similar_sessions WHERE active_task=? AND thread_id=?",(task,thread)):
                    raise missing()
                if meta["actions"]:
                    record(db,owner,task,meta,d["dataset_id"])
                    db.exec_driver_sql("INSERT INTO similar_followups VALUES(?,?,?)",
                         (task,r["frozen"],encode(dict(following=output["following"],actions=meta["actions"]))))
            return dict(**output,actions=[action]+(known["actions"] if known else meta["actions"]))

    @router.get("/{task}/points")
    def points(request:Request,thread:ThreadID,task:Key):
        owner=require(request,thread)
        with rt.turns.enter(owner):
            d,r,_,known=read(owner,task)
            f=StringIO(newline="")
            out=csv.writer(f)
            out.writerow(["dataset","asset","frozen","evidence","start","end","step","power","wind",
                          "distance","dtw","score","state_counts","data_version"])
            for c in [r["query"],*r["matches"],*(known["following"] if known else [])]:
                actual="source" in c
                for i,v in enumerate(c["power"] if actual else c["power"]["values"]):
                    out.writerow([d["dataset_id"],d["asset_id"],r["frozen"],c["evidence_id"],c["start"],c["end"],
                                  i+1,v,None if actual else c["wind"]["values"][i],c.get("distance"),c.get("dtw"),
                                  c.get("score"),encode(c.get("states",{})),d["data_version"]])
            return Response("\ufeff"+f.getvalue(),media_type="text/csv",
                            headers={"Content-Disposition":f'attachment; filename="windows-{task}.csv"'})
    return router
