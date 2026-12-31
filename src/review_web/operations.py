"""只允许本机独立复核线程。业务写入不存在于分析工具集合中。"""
import json,re
from time import time,perf_counter
from typing import Literal
from uuid import uuid4
from fastapi import APIRouter,Request,Response
from pydantic import Field
from .jobs_api import Strict,ThreadID
from .forecast_api import Key
from .similarity_api import Session
from .scada_api import UID
from ..scada import orchestrator as graph,hitl
from ..scada.storage import one,many,missing
from ..scada.jobs import conflict,owned,encode
from ..scada.readers import digest
from ..scada.review_report import render_report,export


class Query(Strict):
    query:str=Field(min_length=1,max_length=320)
    dataset_id:UID
    architecture:Literal["single","skills","multi"]="skills"
    provider:Literal["mock","rule","deepseek"]="rule"
    key:Key


class Draft(Strict):
    task:Key
    key:Key
    note:str=Field(max_length=200)
    confirmed:Literal[True]


class Decision(Strict):
    action:Literal["approve","reject","return","revise"]
    binding:str=Field(pattern="^[0-9a-f]{64}$")
    version:int
    approval:Key
    note:str=Field(default="",max_length=200)
    confirmed:Literal[True]


class Pref(Strict):
    version:int
    mode:Literal["single","skills","multi"]
    confirmed:Literal[True]


class Order(Strict):
    version:int
    confirmed:Literal[True]


def guard(note):
    if re.search(r"(?i)authorization|sk-|api.?key|密码|密钥|[a-z]:[\\/]|/users/|https?://",note):
        raise conflict("请删除凭据、链接和本机路径。")


def routes(rt):
    router=APIRouter(prefix="/api/review")
    store,cat=rt.store,rt.ws.catalog
    def require(req,thread):
        owner=rt.owner(req,thread)
        if store.session(*owner)["forecast_mode"]!="review":raise missing()
        return owner

    @router.post("/session")
    def session(request:Request,body:Session):
        thread=body.thread_id
        if thread:require(request,thread)
        else:
            thread=store.session(request.state.user_id)["thread_id"]
            with store.tx() as db:db.exec_driver_sql("INSERT INTO review_sessions(thread_id) VALUES(?)",(thread,))
        with store.tx(False) as db:
            row=one(db,"SELECT * FROM review_sessions WHERE thread_id=?",(thread,))
            jobs=many(db,"SELECT task_id,status,created,run_id FROM jobs WHERE thread_id=? ORDER BY created DESC",(thread,))
        return dict(thread_id=thread,version=row["version"],pref=row["pref"],jobs=[dict(x) for x in jobs],
            files=[dict(id=k,asset=d["asset_id"]) for k,d in cat.scan().data_by_id.items()])

    @router.post("/preference")
    def prefer(request:Request,thread:ThreadID,body:Pref):
        require(request,thread)
        with store.tx() as db:
            if not db.exec_driver_sql("UPDATE review_sessions SET pref=?,version=version+1 WHERE thread_id=? AND version=?",
                             (body.mode,thread,body.version)).rowcount:raise conflict()
        return dict(version=body.version+1)

    @router.post("/jobs",status_code=202)
    def submit(request:Request,thread:ThreadID,body:Query):
        owner=require(request,thread)
        guard(body.query)
        with rt.turns.enter(owner):
            q=body.query.strip()
            if not q:raise conflict("请输入问题")
            listing=cat.scan().data_by_id
            if body.dataset_id not in listing:raise missing()
            ref=listing[body.dataset_id]
            farm=re.search("([ABC]) *风?场",q.upper())
            farm=farm[1] if farm else ref["farm_id"]
            asset=re.search(r"(\d+) *号(?:风电|风)?机",q)
            event=re.search(r"(?:事件|event) *(\d+)",q,re.I)
            full=bool(re.search("全部|所有|全场|对标|机组比较|本地可用记录",q))
            if not full and not asset and not event and farm!=ref["farm_id"]:raise conflict("请选择对应风场文件。")
            ids=[k for k,d in listing.items() if d["farm_id"]==farm and
                 (not asset or d["asset_id"]==asset[1]) and (not event or d["event_id"]==event[1])
                 and (full or asset or event or k==body.dataset_id)]
            if not ids:raise conflict("范围内没有可读文件。")
            if len(set(re.findall("[ABC] *风?场",q.upper())))>1:raise conflict("一次仅支持一个风场。")
            with store.tx(False) as db:
                m=one(db,"SELECT memory,expires FROM review_sessions WHERE thread_id=?",(thread,))
            memory=json.loads(m["memory"]) if m["memory"] and m["expires"]>time() else []
            prev=memory[-1]["tools"] if memory and ids==memory[-1]["ids"] else None
            p=graph.plan(q,body.architecture,body.provider,prev)
            from ..scada.review_model import advise
            p=advise(p)
            params=dict(mode="review",dataset_ids=ids,farms=[],plan=p)
            task,duplicate=store.submit(owner,body.key,params,listing)
            if not duplicate:
                # 压缩为短期意图与来源 ID。永不写入结论、真值或自由文本。
                memory.append(dict(ids=ids,tools=p["tools"],task=task))
                with store.tx() as db:
                    db.exec_driver_sql("UPDATE review_sessions SET memory=?,expires=? WHERE thread_id=?",
                                       (encode(memory[-4:]),time()+1800,thread))
            rt.runner.wake.set()
            return dict(task_id=task,plan=p,files=ids,duplicate=duplicate)

    def current(r):
        for s in r["scopes"]:
            d=cat.current_dataset(s["dataset_id"])
            if not d or graph.spec(d,s,store.algorithm)!=s:raise conflict("来源或版本变化，请重新分析和申请。")

    def report(owner,task):
        with store.tx(False) as db:
            j=owned(db,owner,task)
            if j["status"]!="completed":raise conflict("等待全部文件完成，失败项请先重试。")
            saved=one(db,"SELECT * FROM reports WHERE task=? AND thread=?",(task,owner[1]))
            if saved:
                r=json.loads(saved["payload"])
                if digest(r)!=saved["seal"]:raise conflict("报告摘要不一致")
                return r
            rows=many(db,"""SELECT f.spec,a.payload FROM job_files f JOIN analysis_results a
                ON f.result_id=a.result_id AND f.cache_key=a.cache_key
                WHERE f.task_id=? AND a.thread_id=? ORDER BY f.ordinal""",(task,owner[1]))
        if len(rows)!=len(json.loads(j["params"])["dataset_ids"]):raise conflict()
        r=render_report(task,j["run_id"],[json.loads(x["payload"]) for x in rows],[json.loads(x["spec"]) for x in rows])
        current(r)
        with store.tx() as db:
            db.exec_driver_sql("INSERT OR IGNORE INTO reports VALUES(?,?,?,?,?,?)",
                               (task,owner[1],j["run_id"],digest(r),encode(r),time()))
            return json.loads(one(db,"SELECT payload FROM reports WHERE task=?",(task,))["payload"])

    @router.get("/reports/{task}")
    def result(request:Request,thread:ThreadID,task:Key):
        return report(require(request,thread),task)

    @router.get("/reports/{task}/{kind}")
    def download(request:Request,thread:ThreadID,task:Key,kind:Literal["html","csv","pdf"]):
        data=export(report(require(request,thread),task),kind)
        return Response(data,media_type={"pdf":"application/pdf","html":"text/html","csv":"text/csv"}[kind],
                headers={"Content-Disposition":f'attachment; filename="review-{task}.{kind}"'})

    def proof(db,owner,task):
        row=one(db,"SELECT * FROM reports WHERE thread=? AND task=?",(owner[1],task))
        if not row:raise missing()
        r=json.loads(row["payload"])
        if digest(r)!=row["seal"] or not any(l["status"]=="completed" for l in r["lines"]):raise conflict("证据不足或已变化")
        current(r)
        return row

    def wrap(tool,data,t):
        return dict(result=data,tool=tool,latency_ms=(perf_counter()-t)*1000,status="completed")

    @router.post("/draft")
    def draft(request:Request,thread:ThreadID,body:Draft):
        t=perf_counter()
        guard(body.note)
        owner=require(request,thread)
        with store.tx() as db:
            return wrap("draft_review",hitl.draft_review(db,owner,proof(db,owner,body.task),body.key,body.note),t)

    @router.get("/orders")
    def orders(request:Request,thread:ThreadID):
        t=perf_counter()
        owner=require(request,thread)
        with store.tx(False) as db:return wrap("list_review_orders",hitl.list_review_orders(db,owner),t)

    @router.get("/orders/{id}")
    def status(request:Request,thread:ThreadID,id:Key):
        t=perf_counter()
        owner=require(request,thread)
        with store.tx(False) as db:return wrap("get_review_status",hitl.get_review_status(db,owner,id),t)

    @router.post("/orders/{id}/decision")
    def decision(request:Request,thread:ThreadID,id:Key,body:Decision):
        t=perf_counter()
        guard(body.note)
        owner=require(request,thread)
        with store.tx() as db:
            r=hitl.get_review_status(db,owner,id)
            if r["order_id"] and body.action=="approve" and r["approval"]==body.approval and r["binding"]==body.binding:
                return wrap("get_review_status",r,t)
            data=hitl.decide(db,owner,id,body,proof(db,owner,r["task"]))
            return wrap("create_review_order" if body.action=="approve" else "decide",data,t)

    @router.post("/orders/{id}/archive")
    def archive(request:Request,thread:ThreadID,id:Key,body:Order):
        t=perf_counter()
        owner=require(request,thread)
        with store.tx() as db:
            r=hitl.get_review_status(db,owner,id)
            if not db.exec_driver_sql("""UPDATE review_orders SET status='archived',version=version+1
                     WHERE application=? AND status='open' AND version=?""",(id,body.version)).rowcount:raise conflict()
            hitl.audit(db,owner[0],id,"archive",body.version,r["order_id"])
            return wrap("get_review_status",hitl.get_review_status(db,owner,id),t)

    @router.get("/models")
    def models(request:Request,thread:ThreadID):
        require(request,thread)
        path=graph.PROJECT/".scada_cache"/"m8"/"results.json"
        return json.loads(path.read_text("utf8")) if path.is_file() else dict(rows=[],curves=[])
    return router
