"""对标与虚拟测点各自使用独立线程。结果、CSV 和问答均核验最近任务及每个来源。"""
import csv
import json
from io import StringIO
from typing import Literal
from fastapi import APIRouter,Request,Response
from pydantic import Field

from .jobs_api import Strict,ThreadID
from .forecast_api import Key
from .scada_api import UID,TIME
from .similarity_api import Session
from ..scada.storage import one,many,missing
from ..scada.jobs import owned,conflict
from ..scada.service import Problem,ACTIONS
from ..scada.forecast import plan_for
from ..scada.profiles import describe
from ..scada.m5_data import TARGETS

Mode=Literal["profiles","virtual"]


class Open(Session):
    mode:Mode


class Period(Strict):
    start:TIME
    end:TIME


class Query(Strict):
    dataset_ids:list[UID]=Field(min_length=1,max_length=5)
    periods:dict[UID,Period]=Field(default_factory=dict,max_length=5)
    width:float=.5
    minimum:int=Field(default=30,ge=2,le=10000)
    state:int=Field(default=0,ge=0,le=2)
    idempotency_key:Key


class Question(Strict):
    query:str=Field(min_length=1,max_length=200)


def routes(rt):
    router=APIRouter(prefix="/api/m5")
    store,cat=rt.store,rt.ws.catalog

    def require(req,thread):
        owner=rt.owner(req,thread)
        mode=store.session(*owner)["forecast_mode"]
        if mode not in ("profiles","virtual"):
            raise missing()
        return owner,mode

    @router.post("/session")
    def session(request:Request,body:Open):
        thread=body.thread_id
        if thread:
            if require(request,thread)[1]!=body.mode:
                raise missing()
        else:
            thread=store.session(request.state.user_id)["thread_id"]
            with store.tx() as db:
                db.exec_driver_sql("INSERT INTO m5_sessions(thread_id,mode) VALUES(?,?)",(thread,body.mode))
        with store.tx(False) as db:
            r=one(db,"SELECT active_task FROM m5_sessions WHERE thread_id=?",(thread,))
        return dict(thread_id=thread,task_id=r["active_task"])

    @router.get("/catalog")
    def catalog(request:Request,thread:ThreadID):
        _,mode=require(request,thread)
        return [dict(id=k,farm=d["farm_id"],asset=d["asset_id"],start=d["start"],end=d["last"],
                     target=TARGETS[d["farm_id"]]) for k,d in cat.scan().data_by_id.items()
                if not plan_for(d)["reason"] and (mode=="virtual" or d["status_verified"])]

    @router.post("/jobs",status_code=202)
    def submit(request:Request,thread:ThreadID,body:Query):
        owner,mode=require(request,thread)
        with rt.turns.enter(owner):
            catalog=cat.scan().data_by_id
            ids=body.dataset_ids
            if len(set(ids))!=len(ids) or not set(ids)<=catalog.keys() or not body.periods.keys()<=set(ids):
                raise missing()
            if mode=="profiles":
                if len({catalog[k]["farm_id"] for k in ids})!=1 or len({catalog[k]["asset_id"] for k in ids})<2:
                    raise conflict("请选择同一风场的不同机组。")
            elif len(ids)!=1 or body.periods:
                raise conflict("温度实验使用单文件固定留出段。")
            params=dict(mode=mode,farms=[],**body.model_dump(exclude={"idempotency_key"}))
            try:
                task,dup=store.submit(owner,body.idempotency_key,params,catalog)
            except ValueError:
                raise Problem("INVALID_RANGE","检查状态定义、单位、分箱参数及文件内十分钟起止格。",422) from None
            rt.runner.wake.set()
            return dict(task_id=task,duplicate=dup)

    def read(owner,mode,task,q="",export=False):
        from ..scada.m5_agent import answer
        with store.tx(False) as db:
            job=owned(db,owner,task)
            if job["status"]!="completed":
                raise missing()
            rows=many(db,"""SELECT f.spec,a.payload,a.result_id,t.detail,t.tool_ms,t.status,t.cache_hit
             FROM m5_sessions s JOIN job_files f ON f.task_id=s.active_task
             JOIN analysis_results a ON a.result_id=f.result_id AND f.cache_key=a.cache_key
             JOIN tool_runs t ON t.tool_call_id=(SELECT b.tool_call_id FROM tool_runs b
                WHERE b.task_id=f.task_id AND b.dataset_id=f.dataset_id AND b.thread_id=s.thread_id
                ORDER BY b.created DESC LIMIT 1)
             WHERE s.thread_id=? AND s.active_task=? AND a.thread_id=s.thread_id
             AND f.status='completed' ORDER BY f.ordinal""",(owner[1],task))
            if not rows or len(rows)!=len(json.loads(job["params"])["dataset_ids"]):
                raise missing()
            blobs=one(db,"SELECT estimates,scores FROM sensor_batches WHERE result_id=?",
                      (rows[0]["result_id"],)) if export and mode=="virtual" else None
        actions,results,scopes=[],[],[]
        for row in rows:
            spec=json.loads(row["spec"])
            d=cat.current_dataset(spec["dataset_id"])
            try:
                valid=d and spec["mode"]==mode and describe(d,spec,store.algorithm)==spec
            except ValueError:
                valid=False
            if not valid:
                raise conflict("数据或算法版本已改变，请重新提交。")
            r=json.loads(row["payload"])
            a=json.loads(row["detail"])
            a.update(tool=spec["tool"],action=ACTIONS[spec["tool"]]+" · "+d["dataset_id"],
                     status="cached" if row["cache_hit"] else row["status"],latency_ms=row["tool_ms"],
                     evidence_ids=[r["evidence_id"]])
            actions.append(a)
            results.append(r)
            scopes.append(spec)
        try:
            report=answer(results,scopes,q)
        except ValueError:
            raise conflict("证据不一致，请重新提交。") from None
        return dict(**report,task_id=task,files=results,actions=actions),blobs

    @router.get("/{task}/result")
    def result(request:Request,thread:ThreadID,task:Key):
        return read(*require(request,thread),task)[0]

    @router.post("/{task}/ask")
    def ask(request:Request,thread:ThreadID,task:Key,body:Question):
        r,_=read(*require(request,thread),task,body.query)
        return dict(answer=r["answer"],refs=r["refs"])

    @router.get("/{task}/points")
    def points(request:Request,thread:ThreadID,task:Key):
        r,blobs=read(*require(request,thread),task,export=True)
        if r["comparison"]:
            rows=profile_rows(r["files"],r["comparison"])
        else:
            from ..scada.m5_scoring import export_rows
            if not blobs:
                raise missing()
            rows=export_rows(r["files"][0],blobs["estimates"],blobs["scores"])
        buf=StringIO(newline="")
        writer=None
        for row in rows:
            if not writer:
                writer=csv.DictWriter(buf,fieldnames=list(row))
                writer.writeheader()
            writer.writerow(row)
        return Response("\ufeff"+buf.getvalue(),media_type="text/csv",
                        headers={"Content-Disposition":f'attachment; filename="m5-{task}.csv"'})
    return router


def profile_rows(records,view):
    for r in records:
        s=r["scope"]
        for b in r["bins"]:
            yield dict(**{k:s[k] for k in ("dataset_id","asset_id","start","end","model","data_version","state","minimum","width")},
                       evidence_id=r["evidence_id"],bin=b["bin"],lo=b["lo"],hi=b["hi"],reference=r["reference"],
                       common=b["bin"] in view["common"],stability=b["stability"],
                       **{k+"_"+f:v for k in ("raw","relative","hour","temp","delta","vibration") for f,v in b[k].items()})
