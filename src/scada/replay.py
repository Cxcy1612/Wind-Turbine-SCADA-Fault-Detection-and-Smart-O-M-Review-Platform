"""盲回放的持久化边界。每个会话只有一个活动选区，冻结记录与揭晓分别只追加。"""
import json
from time import time
from uuid import uuid4

from .backtest import METHOD, describe_forecast, summarize, point_lines, CSV_KEYS
from .forecast import (at, position, scope_for_spec, open_tape, history_window,
                       forecast_power, reveal_forecast_actuals)
from .jobs import conflict, encode, owned
from .readers import digest
from .service import Trace, Problem
from .storage import one, many, missing


def context(db, owner, revision=None):
    row=one(db,"""SELECT mode,selection,revision FROM forecast_context JOIN agent_sessions USING(thread_id)
                  WHERE user_id=? AND thread_id=?""",owner)
    if not row:
        raise missing()
    if revision is not None and revision!=row["revision"]:
        raise conflict("回放起点已切换，请刷新。")
    return row


def checked(store,catalog,spec):
    d=catalog.current_dataset(spec["dataset_id"])
    if d is None or spec!=describe_forecast(d,spec,store.algorithm):
        raise Problem("SOURCE_CHANGED","文件或模型版本已变，请创建新任务。旧预测未被改写。",409)


def training(store,catalog,owner,task,dataset,t):
    # 未达到训练截止时 SQL 也不取出权重或拟合摘要。
    with store.tx(False) as db:
        owned(db,owner,task)
        row=one(db,"""SELECT f.spec, CASE WHEN json_extract(f.spec,'$.plan.train_cutoff')<=?
                      THEN json_extract(a.payload,'$.model') END AS model
                      FROM job_files f JOIN analysis_results a ON f.result_id=a.result_id AND f.cache_key=a.cache_key
                      WHERE f.task_id=? AND f.dataset_id=? AND a.thread_id=? AND f.status='completed'""",
                (t,task,dataset,owner[1]))
    if not row:
        raise missing()
    spec=json.loads(row["spec"])
    if spec["mode"]!="prepare":
        raise missing()
    checked(store,catalog,spec)
    return spec,json.loads(row["model"]) if row["model"] else None


def tape_for(catalog,spec):
    try:
        return open_tape(catalog.cache,scope_for_spec(spec),spec["plan"])
    except (OSError,ValueError):
        raise conflict("本地时间格索引缺失，请重新准备该文件。") from None


def select_window(store,catalog,owner,task,dataset,t,revision):
    spec,_=training(store,catalog,owner,task,dataset,t)
    plan=spec["plan"]
    try:
        hist=history_window(tape_for(catalog,spec),plan,t)
    except ValueError:
        raise Problem("INVALID_RANGE","起点必须在本文件时间轴上，且对齐十分钟格。") from None
    sel=dict(task_id=task,scope=scope_for_spec(spec),history=hist,forecast_id=None,method=METHOD)
    with store.tx() as db:
        if context(db,owner,revision)["mode"]!="blind":
            raise missing()
        db.exec_driver_sql("UPDATE forecast_context SET selection=?,revision=revision+1 WHERE thread_id=?",
                           (encode(sel),owner[1]))
    return dict(**sel,revision=revision+1)


def selection(store,catalog,owner,rev=None,ident=None):
    with store.tx(False) as db:
        row=context(db,owner,rev)
        if row["mode"]!="blind" or not row["selection"]:
            raise missing()
        sel=json.loads(row["selection"])
        if ident and sel["forecast_id"]!=ident:
            raise missing()
    spec,model=training(store,catalog,owner,sel["task_id"],sel["scope"]["dataset_id"],sel["history"]["t"])
    if sel["method"]!=METHOD or scope_for_spec(spec)!=sel["scope"]:
        raise conflict("该选区已过期，请重新选取。")
    return sel,spec,model,row["revision"]


def run_tool(rt,owner,task,scope,fn,size,*args,started):
    trace=Trace(owner[1],task,started=started)
    trace.user=owner[0][:16]
    trace.scope=scope
    result=trace.call(fn,scope.get("dataset_id","同起点评分"),size,*args,params=scope,
                      validate=lambda x:isinstance(x,(dict,list)) and bool(x))
    meta=trace.finish(rt.ws.log_dir,origin="local_forecast")
    return result,meta


def record(db,owner,task,meta,dataset):
    for row in meta["actions"]:
        db.exec_driver_sql("INSERT INTO tool_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
            (row["tool_call_id"],owner[1],task,meta["run_id"],row["tool"],dataset,row["status"],
             row["queue_ms"],row["latency_ms"],row["total_ms"],int(row["cache_hit"]),row["started_at"],encode(row)))


def freeze(rt,owner,revision,started):
    store,cat=rt.store,rt.ws.catalog
    sel,spec,model,_=selection(store,cat,owner,revision)
    window,scope,task=sel["history"],sel["scope"],sel["task_id"]
    if window["values"][-1] is None:
        raise Problem("T_UNOBSERVED","当前格没有有效功率，请手动重新选择，系统不会自动平移。")
    key=digest([owner,task,"blind",spec,window,model and model["model_version"]])
    with store.tx(False) as db:
        existing=one(db,"SELECT * FROM forecasts WHERE thread_id=? AND cache_key=?",(owner[1],key))
    if existing:
        payload=json.loads(existing["payload"])
    else:
        pred,trace=run_tool(rt,owner,task,dict(**scope,t=window["t"],version=key),forecast_power,
                            lambda r:len(r["points"]),window,model,started=started)
        payload=dict(forecast_id=uuid4().hex,task_id=task,scope=scope,history=window,**pred,trace=trace,
                     method=METHOD,mode="blind",visible_at=window["t"])
    checked(store,cat,spec)
    with store.tx() as db:
        context(db,owner,revision)
        if not existing:
            db.exec_driver_sql("INSERT INTO forecasts VALUES(?,?,?,?,?,?)",
                               (payload["forecast_id"],owner[1],task,key,encode(payload),time()))
            record(db,owner,task,payload["trace"],scope["dataset_id"])
        sel.pop("revealed",None)
        sel["forecast_id"]=payload["forecast_id"]
        db.exec_driver_sql("UPDATE forecast_context SET selection=? WHERE thread_id=?",(encode(sel),owner[1]))
    return payload


def frozen(rt,owner,ident,revision=None):
    sel,spec,_,_=selection(rt.store,rt.ws.catalog,owner,revision,ident)
    with rt.store.tx(False) as db:
        row=one(db,"SELECT payload FROM forecasts WHERE forecast_id=? AND thread_id=? AND task_id=?",
                (ident,owner[1],sel["task_id"]))
    if not row:
        raise missing()
    p=json.loads(row["payload"])
    if (p["scope"]!=sel["scope"] or p["history"]!=sel["history"] or p["method"]!=METHOD or
        p["input_version"]!=digest(sel["history"])):
        raise conflict("证据范围不一致。")
    return p,spec


def mark_revealed(db,owner,revision):
    sel=json.loads(context(db,owner,revision)["selection"])
    sel["revealed"]=True
    db.exec_driver_sql("UPDATE forecast_context SET selection=? WHERE thread_id=?",(encode(sel),owner[1]))


def reveal(rt,owner,ident,revision,started):
    p,spec=frozen(rt,owner,ident,revision)
    with rt.store.tx(False) as db:
        old=one(db,"SELECT payload FROM forecast_reveals WHERE forecast_id=?",(ident,))
    if old:
        with rt.store.tx() as db:
            mark_revealed(db,owner,revision)
        return json.loads(old["payload"])
    tape=tape_for(rt.ws.catalog,spec)
    values,meta=run_tool(rt,owner,p["task_id"],dict(**p["scope"],forecast_id=ident),
                        reveal_forecast_actuals,lambda r:sum(v["actual"] is not None for v in r),
                        tape,spec["plan"],p["points"],started=started)
    checked(rt.store,rt.ws.catalog,spec)
    result=dict(forecast_id=ident,mode="revealed",scores=values,trace=meta)
    with rt.store.tx() as db:
        mark_revealed(db,owner,revision)
        db.exec_driver_sql("INSERT INTO forecast_reveals VALUES(?,?,?)",(ident,encode(result),time()))
        record(db,owner,p["task_id"],meta,p["scope"]["dataset_id"])
    return result


def batch_items(rt,owner,task):
    with rt.store.tx(False) as db:
        if context(db,owner)["mode"]!="evaluation":
            raise missing()
        job=owned(db,owner,task)
        if json.loads(job["params"]).get("mode")!="evaluation":
            raise missing()
        if job["status"] not in ("completed","partial"):
            raise conflict("回测尚未完成。")
        rows=many(db,"""SELECT a.result_id,a.payload FROM job_files f JOIN analysis_results a
                  ON a.result_id=f.result_id AND a.cache_key=f.cache_key JOIN forecast_batches b ON b.result_id=a.result_id
                  WHERE f.task_id=? AND a.thread_id=? AND f.status='completed' ORDER BY f.ordinal""",(task,owner[1]))
    items=[]
    for row in rows:
        v=json.loads(row["payload"])
        checked(rt.store,rt.ws.catalog,v["scope"])
        items.append(dict(result_id=row["result_id"],**v))
    if not items:
        raise missing()
    return items


def export_batch(store,items):
    yield ",".join(CSV_KEYS)+"\n"
    for v in items:
        with store.tx(False) as db:
            row=one(db,"SELECT predictions,observations FROM forecast_batches WHERE result_id=?",(v["result_id"],))
        yield from point_lines(v["scope"],v["model"],v["frozen_hash"],row["predictions"],row["observations"])


def evaluate_forecasts(items):
    """这里只汇总 M2 作业已冻结并计分的结果。问答不调用拟合或全量回测。"""
    return summarize(items)


def summary(rt,owner,task,started):
    items=batch_items(rt,owner,task)
    data,trace=run_tool(rt,owner,task,dict(task=task,sources=digest([x["result_id"] for x in items])),
                         evaluate_forecasts,lambda r:len(r["files"]),items,started=started)
    with rt.store.tx() as db:
        record(db,owner,task,trace,None)
    return dict(**data,task_id=task,trace=trace,mode="evaluation")
