"""补检仅可缩窄到已授权选区内部，不填补空格，不以缺测推断启停。"""
from datetime import timedelta

from ..agent.governance import Fault
from .analysis import summarize_operating_states
from .readers import digest, read_projection, timestamp


def inspect_window(dataset, cache, signal, start, end):
    rows=read_projection(dataset,cache)
    grid,_=summarize_operating_states(dataset,rows,start,end)
    ticks=[p["time"] for p in grid if p["state"]=="0" and p[signal] is not None]
    return dict(count=len(ticks),ticks=ticks,signal=signal,start=start,end=end,version=dataset["data_version"])


def check_window(ws,result,trace,signal,start,end):
    scope=result["scope"]
    uid=scope.get("dataset_id")
    if trace.task_id!=result["task_id"] or trace.scope!=scope or not uid:
        raise Fault("scope_mismatch")
    dataset=ws.catalog.current_dataset(uid)
    if not dataset:raise Fault("file_not_found")
    if not dataset["status_verified"]:raise Fault("unsupported_state")
    if result["kind"]=="history" and (not result["aligned"] or not result["sampling"]):
        raise Fault("scope_mismatch")
    version=(result.get("sampling") or {}).get("version",scope["data_version"])
    if dataset["data_version"]!=version:raise Fault("source_changed")
    a,b=timestamp(start),timestamp(end)
    if signal not in ("wind","power") or not timedelta(0)<b-a<=timedelta(days=1):
        raise Fault("invalid_arguments")
    if not timestamp(scope["start"])<=a<b<=timestamp(scope["end"]):raise Fault("scope_mismatch")
    start,end=a.isoformat(),b.isoformat()
    params=dict(signal=signal,start=start,end=end,version=version)
    step=timedelta(seconds=dataset["step_seconds"])

    def valid(r):
        if (ws.catalog.current_dataset(uid) or {}).get("data_version")!=version:raise Fault("source_changed")
        return (all(r.get(k)==v for k,v in params.items()) and r["count"]==len(set(r["ticks"]))==len(r["ticks"])
                and all(a<=timestamp(t)<b and not (timestamp(t)-a)%step for t in r["ticks"]))

    # 同测点的交叠子区间不重复算增量。原始读数和时间行均不写入轨迹。
    r=trace.call(inspect_window,uid,lambda x:x["count"],dataset,ws.catalog.cache,signal,start,end,
                 params=params,validate=valid,sufficient=lambda x:x["count"]>0,
                 proofs=lambda x:{digest([uid,version,signal,t]) for t in x["ticks"]},
                 supplement=True,isolated=True)
    return {k:v for k,v in r.items() if k!="ticks"}


def adjacent(ws,result,trace,signal):
    """只取首个缺口两侧各一小时。已成功的部分始终保留。"""
    scope=result["scope"]
    gaps=(result.get("sampling") or result.get("quality") or {}).get("gaps",[])
    if not scope.get("start") or not scope.get("end"):raise Fault("missing_data")
    if result["kind"]=="raw" and not result["quality"]["status_verified"]:raise Fault("unsupported_state")
    left,right=timestamp(scope["start"]),timestamp(scope["end"])
    for gap in gaps:
        a,b=timestamp(gap["start"]),timestamp(gap["end"])
        if a>=right or b<=left:continue
        one=timedelta(hours=1)
        for label,x,y in (("缺口前",max(left,a-one),a),("缺口后",b,min(right,b+one))):
            if x<y:
                yield dict(side=label,**check_window(ws,result,trace,signal,x.isoformat(),y.isoformat()))
        break
