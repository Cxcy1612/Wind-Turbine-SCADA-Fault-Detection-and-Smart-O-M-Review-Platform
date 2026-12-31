"""M5 独立评分端。输入为不可变估计字节串和按格留出的真值，不能调用估计器。"""
import json
import zlib
from hashlib import sha256
import numpy as np
from .forecast import at


def pack(data):
    return zlib.compress(json.dumps(data,allow_nan=False,separators=(",",":")).encode(),3)


def unpack(blob):
    return json.loads(zlib.decompress(blob))


def values(v):
    return [float(x) if np.isfinite(x) else None for x in v]


def metrics(truth,pred,valid,radius,us,baseline):
    success=int(np.isfinite(pred).sum())
    err=np.abs(truth[valid]-pred[valid])
    n=len(err)
    ref=float(np.abs(truth[valid]-baseline[valid]).mean()) if n else None
    mae=float(err.mean()) if n else None
    return dict(n=n,total=len(truth),known=int(np.isfinite(truth).sum()),success=success,
                unavailable=len(truth)-success,coverage=success/len(truth) if len(truth) else None,
                mae=mae,rmse=float(np.sqrt((err**2).mean())) if n else None,
                p95=float(np.percentile(err,95)) if n else None,
                improvement=1-mae/ref if ref else None,
                interval_coverage=float(np.mean(err<=radius)) if n and radius is not None else None,
                width=2*radius if radius is not None else None,us=us)


def score(blob,truth,plan,timings):
    estimates=unpack(blob)
    summary,scored={},{}
    for mode,data in estimates.items():
        idx=np.array(data["index"],dtype=int)
        assert (idx>=plan["eval_start"]).all() and (idx<plan["length"]).all()
        actual=truth[idx]
        methods={k:np.array(v,float) for k,v in data["estimates"].items()}
        common=np.isfinite(actual)&np.isfinite(list(methods.values())).all(axis=0)
        rows={k:metrics(actual,v,common,data["radius"][k],timings[mode][k],methods["median"])
              for k,v in methods.items()}
        scored[mode]=dict(actual=values(actual),common=common.tolist())
        # 只截取一个不跨断点的展示窗。散点在其原始位置上标记。
        start=int(idx[0]) if len(idx) else plan["eval_start"]
        end=min(plan["length"],start+(6 if mode=="hour" else 144))
        show=np.flatnonzero((idx>=start)&(idx<end))
        preview=np.full(end-start,np.nan)
        preview[idx[show]-start]=methods["multi"][show]
        errors=np.abs(actual[common]-methods["multi"][common])
        count,edges=np.histogram(errors,bins=10)
        summary[mode]=dict(metrics=rows,calibration_n=data["calibration_n"],blocks=data["blocks"],
            preview=dict(start=at(plan,start) if len(idx) else None,actual=values(truth[start:end]),
                         estimate=values(preview),mask=(idx[show]-start).tolist()),
            histogram=dict(n=count.tolist(),edges=edges.tolist()))
    return summary,pack(dict(seal=sha256(blob).hexdigest(),points=scored))


def export_rows(r,estimates,scores):
    data=unpack(scores)
    if sha256(estimates).hexdigest()!=data["seal"] or data["seal"]!=r["frozen"] or sha256(scores).hexdigest()!=r["scored"]:
        raise ValueError("INVALID_OUTPUT")
    s=r["scope"]
    for mode,e in unpack(estimates).items():
        a=data["points"][mode]
        for j,i in enumerate(e["index"]):
            for name,ys in e["estimates"].items():
                y=ys[j]
                rad=e["radius"][name]
                interval=y is not None and rad is not None
                yield dict(dataset_id=s["dataset_id"],asset_id=s["asset_id"],mode=mode,method=name,index=i,
                    target=r["fields"]["target"]["field"],time=at(s["plan"],i),estimate=y,is_estimated=y is not None,
                    low=y-rad if interval else None,high=y+rad if interval else None,
                    actual=a["actual"][j],scored=a["common"][j],model_version=r["model_version"],evidence_id=r["evidence_id"])
