"""逐时距冻结、独立评分与分层聚合。所有位置均指原始时间网格，绝不按剩余行偏移。"""
from collections import defaultdict
import csv
import gzip
from io import StringIO
from math import sqrt
from pathlib import Path
from time import perf_counter

import numpy as np
from .forecast import (HORIZONS, POLICY, VERSION, WINDOW, at, features, infer, plan_for,
                       prepare, scope_for, train_models)
from .readers import digest

METHOD = digest([VERSION,Path(__file__).read_text("utf8")])
REASONS = ("observed","gap","missing_power","conflict","after_end")
COUNT_KEYS = ("candidates","baseline","ridge","truth","common","baseline_scored","baseline_only",
              "origin_zero","origin_gap","origin_missing_power","origin_conflict","target_zero",
              "target_gap","target_missing_power","target_conflict","after_end","window_short",
              "model_unavailable","trainable","train_boundary","calibration_n","calibration_boundary")
SUM_KEYS = ("base_sum","base_sq","ridge_sum","ridge_sq","alone_sum","alone_sq")
CSV_KEYS = ["farm_id","asset_id","dataset_id","event_id","data_version","model_version",
            "origin","horizon","target","origin_status","baseline","ridge","degradation",
            "actual","target_status","baseline_ae","ridge_ae"]


def describe_forecast(d, params, algorithm):
    mode = params["mode"]
    return dict(**scope_for(d),mode=mode,plan=plan_for(d),method=METHOD,algorithm=algorithm,
                horizons=list(HORIZONS),tool="train_power_models" if mode=="prepare" else "evaluate_forecasts")


def metrics(raw):
    d = dict(raw)
    n, nb = raw["common"],raw["baseline_scored"]
    for k,name,m in [("base","baseline",n),("ridge","ridge",n),("alone","baseline_all",nb)]:
        d[name+"_mae"] = raw[k+"_sum"]/m if m else None
        d[name+"_rmse"] = sqrt(raw[k+"_sq"]/m) if m else None
    a,b = d["baseline_mae"],d["ridge_mae"]
    d.update(improvement=1-b/a if a else None, coverage=n/raw["candidates"] if raw["candidates"] else None,
             verdict=("证据不足" if not n else "持平" if abs(a-b)<=1e-12 else "支持" if b<a else "落后"))
    return d


def predict_grid(power, plan, model, first, stop):
    """仅向后取窗。评估时从上一时段借历史，标签和未来状态均不作为输入。"""
    if first<plan["train_stop"] or stop>len(power) or model["train_cutoff"]>at(plan,first):
        raise ValueError("MODEL_CUTOFF")
    data = power[:stop]
    x = features(data,first)
    y = [data[first:]]
    for h in HORIZONS:
        y.append(infer(x,model["fits"][str(h)]["params"]))
    # 缺格时当前特征不可用，持久性基线独立保留。
    return np.column_stack(y).astype("<f8",copy=False)


def diagnose(power,plan,model):
    left,right = plan["train_stop"],plan["eval_start"]
    pred = predict_grid(power,plan,model,left,right)
    out = {}
    for j,h in enumerate(HORIZONS,1):
        k = h//10
        errors = pred[:-k,j]-power[left+k:right]
        e = errors[np.isfinite(errors)]
        out[str(h)] = dict(n=len(e),boundary_dropped=min(k,len(pred)),
                           last_label=at(plan,left+k+np.flatnonzero(np.isfinite(errors))[-1]) if len(e) else None,
                           mae=float(np.abs(e).mean()) if len(e) else None)
    return out


def evaluate_forecasts(frozen, observed, plan, model, calibration):
    """评分端只收到不可变预测和评估段的实测网格。末尾越界仍计候选，不能计误差。"""
    n = len(observed)
    pred = np.frombuffer(frozen,dtype="<f8").reshape(n,4)
    if n!=plan["length"]-plan["eval_start"]:
        raise ValueError("AXIS_MISMATCH")
    current = pred[:,0]
    good = np.isfinite(current)
    stats = []
    for j,h in enumerate(HORIZONS,1):
        k = h//10
        fit,cal = model["fits"][str(h)],calibration[str(h)]
        truth = np.full(n,np.nan)
        truth[:-k] = observed["power"][k:]
        ridge = pred[:,j]
        present = np.isfinite(truth)
        eligible = np.isfinite(ridge)
        paired = eligible & present & good
        solo = good & present
        raw = dict(candidates=n,baseline=int(good.sum()),ridge=int(eligible.sum()),truth=int(present.sum()),
                   common=int(paired.sum()),baseline_scored=int(solo.sum()),baseline_only=int((good & ~eligible).sum()),
                   origin_zero=int((current==0).sum()),target_zero=int((truth==0).sum()),after_end=min(k,n),
                   trainable=fit["n"],train_boundary=fit["boundary_dropped"],calibration_n=cal["n"],
                   calibration_boundary=cal["boundary_dropped"])
        for code in range(1,4):
            raw["origin_"+REASONS[code]]=int((observed["reason"]==code).sum())
            raw["target_"+REASONS[code]]=int((observed["reason"][k:]==code).sum())
        for key,v,mask in [("base",current,paired), ("ridge",ridge,paired), ("alone",current,solo)]:
            diff = v[mask]-truth[mask]
            raw[key+"_sum"],raw[key+"_sq"] = float(np.abs(diff).sum()),float(np.square(diff).sum())
        raw["window_short"] = raw["baseline_only"] if fit["params"] else 0
        raw["model_unavailable"] = raw["baseline_only"]-raw["window_short"]
        stats.append(dict(horizon=h,**metrics(raw)))
    return stats


def compute_forecast(d,cache,spec):
    start=perf_counter()
    if describe_forecast(d,spec,spec["algorithm"])!=spec:
        raise ValueError("SOURCE_CHANGED")
    plan=spec["plan"]
    tape=prepare(d,cache,plan)
    model=train_models(tape["power"][:plan["train_stop"]],plan)
    result=dict(scope=spec, model=model, counts={"trained":sum(bool(m["params"]) for m in model["fits"].values())})
    if spec["mode"]=="evaluation":
        left=plan["eval_start"]
        calibration=diagnose(tape["power"][:left],plan,model)
        # 先冻结字节，再将副本交给评分。盲准备任务根本不走此分支。
        frozen=predict_grid(tape["power"],plan,model,left,len(tape)).tobytes()
        actual=tape[left:]
        stats=evaluate_forecasts(frozen,actual,plan,model,calibration)
        result.update(calibration=calibration, stats=stats, frozen_hash=digest_bytes(frozen),
                      audit=dict(rows=d["rows"],observed=d["observed"],duplicates=d["duplicates"],
                                 conflicts=len(d["conflicts"]),gaps=d["missing_rows"],step_seconds=d["step_seconds"],
                                 status_verified=d["status_verified"],raw_version=d["raw_version"],
                                 power_zeros=int((tape["power"]==0).sum()),invalid_power=int((tape["reason"]==2).sum())),
                      _blobs=(gzip.compress(frozen,compresslevel=1,mtime=0),
                              gzip.compress(actual.tobytes(),compresslevel=1,mtime=0)))
    return result,(perf_counter()-start)*1000


def digest_bytes(x):
    from hashlib import sha256
    return sha256(x).hexdigest()


def point_lines(spec,model,expected,forecasts,actuals):
    """逐文件导出，保留失败起点和未揭晓值的空字段，完整保留浮点精度。"""
    frozen = gzip.decompress(forecasts)
    if digest_bytes(frozen)!=expected:
        raise ValueError("CORRUPT_FREEZE")
    pred=np.frombuffer(frozen,dtype="<f8").reshape(-1,4)
    obs=np.frombuffer(gzip.decompress(actuals),dtype=[("power","<f8"),("reason","u1")])
    p=spec["plan"]
    dates=[at(p,i) for i in range(p["eval_start"],p["length"]+6)]
    prefix=[spec[k] for k in CSV_KEYS[:5]]+[model["model_version"]]
    buffer=StringIO()
    writer=csv.writer(buffer,lineterminator="\n")
    for i,row in enumerate(pred):
        for j,h in enumerate(HORIZONS,1):
            ix=i+h//10
            why=4 if ix>=len(obs) else int(obs[ix]["reason"])
            actual=None if why else float(obs[ix]["power"])
            base,ridge=[float(v) if np.isfinite(v) else None for v in (row[0],row[j])]
            gap=("origin_invalid" if base is None else "model_unavailable" if not model["fits"][str(h)]["params"]
                 else "window_short" if ridge is None else "")
            writer.writerow([*prefix,dates[i],h,dates[ix],REASONS[int(obs[i]["reason"])],base,ridge,gap,actual,
                             REASONS[why],*(None if actual is None or v is None else abs(actual-v) for v in (base,ridge))])
        if buffer.tell()>131072:
            yield buffer.getvalue()
            buffer.seek(0)
            buffer.truncate()
    yield buffer.getvalue()


def summarize(items):
    """仅同场同机组累加同尺度误差。跨机组只取可定义的相对改善的等权平均。"""
    files,assets,farms,overall=[],[],[],[]
    groups=defaultdict(list)
    for item in items:
        d=item["scope"]
        for row in item["stats"]:
            files.append({**{k:d[k] for k in CSV_KEYS[:4]},**row})
            groups[d["farm_id"],d["asset_id"],row["horizon"]].append(row)
    for (farm,asset,h),rows in sorted(groups.items()):
        sums={k:sum(r[k] for r in rows) for k in COUNT_KEYS+SUM_KEYS}
        assets.append(dict(farm_id=farm,asset_id=asset,horizon=h,files=len(rows),**metrics(sums)))
    for farm in sorted({d["farm_id"] for d in assets})+[None]:
        for h in HORIZONS:
            group=[d for d in assets if d["horizon"]==h and (not farm or d["farm_id"]==farm)]
            usable=[d["improvement"] for d in group if d["improvement"] is not None]
            stats={k:sum(d[k] for d in group) for k in COUNT_KEYS}
            macro=sum(usable)/len(usable) if usable else None
            verdict="证据不足" if macro is None else "持平" if abs(macro)<=1e-12 else "支持" if macro>0 else "落后"
            (farms if farm else overall).append(dict(farm_id=farm,horizon=h,assets=len(group),included=len(usable),
                excluded=len(group)-len(usable),macro=macro,verdict=verdict,
                coverage=stats["common"]/stats["candidates"] if stats["candidates"] else None,
                outcomes={v:sum(d["verdict"]==v for d in group) for v in ("支持","持平","落后","证据不足")},**stats))
    return dict(policy=POLICY,files=files,assets=assets,farms=farms,overall=overall)
