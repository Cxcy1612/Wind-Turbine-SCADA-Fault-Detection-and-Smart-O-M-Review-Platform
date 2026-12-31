"""同场历史分布对比。只对各文件状态 0 的 P95 归一值作有符号差，保留原尺度供核对。"""
from pathlib import Path
from statistics import fmean
import numpy as np

from .forecast import plan_for, position
from .m5_data import PROJECTION, mapping, project
from .readers import digest

VERSION = digest([PROJECTION, Path(__file__).read_text("utf8"), np.__version__])
TOOLS = {"profiles":"compare_operating_profiles","virtual":"evaluate_virtual_sensor"}


def describe(d, params, algorithm):
    mode = params["mode"]
    plan = plan_for(d)
    if plan["reason"]:
        raise ValueError("UNSUPPORTED_GRID")
    s = {k:d[k] for k in ("farm_id","asset_id","dataset_id","data_version","event_id")}
    s.update(mode=mode,algorithm=algorithm,tool=TOOLS[mode],plan=plan)
    if mode=="virtual":
        from .virtual_sensor import VERSION as model
        return dict(**s,model=model)
    schema = d["schema"]
    if (not d["status_verified"] or not schema["status_verified"] or not schema["wind_verified"]
            or schema["wind_unit"]!="m/s" or schema["power_unit"]!="原数据尺度"):
        raise ValueError("INCOMPATIBLE_SCALE")
    period = params.get("periods",{}).get(d["dataset_id"],params)
    start,end = period.get("start",d["start"]),period.get("end",d["last"])
    i,j = position(plan,start),position(plan,end)+1
    width,minimum,state = params.get("width",.5),params.get("minimum",30),params.get("state",0)
    if i>=j or width not in (.25,.5,1,2) or not 2<=minimum<=10000 or state not in (0,1,2):
        raise ValueError("INVALID_RANGE")
    return dict(**s,model=VERSION,start=start,end=end,i=i,j=j,width=width,minimum=minimum,state=state,
                scale="state0_file_p95",wind_unit="m/s")


def distribution(series):
    x = series[np.isfinite(series)]
    if not len(x):
        return dict(n=0,p10=None,p50=None,p90=None,sd=None)
    l,m,h = np.percentile(x,[10,50,90]).tolist()
    return dict(n=len(x),p10=l,p50=m,p90=h,sd=float(x.std()))


def compare_operating_profiles(d, cache, scope):
    """先按文件计算，最后才按共同箱连接。六格窗口全部满足筛选，按末格的风速归箱。"""
    fields = mapping(d)
    a = project(d,cache)
    p = a["power"]
    ref = p[(a["status"]==0)&np.isfinite(p)]
    scale = float(np.percentile(ref,95)) if len(ref) else None
    if scale is not None and scale<=0:
        scale = None
    view = {k:v[scope["i"]:scope["j"]] for k,v in a.items()}
    p,w,s = (view[k] for k in ("power","wind","status"))
    known = np.isin(s,np.arange(6))
    selected = s==scope["state"]
    ok = selected & np.isfinite(w) & np.isfinite(p)
    excluded = dict(unknown=int((~known).sum()),state=int((known & ~selected).sum()),
                    wind=int((selected & ~np.isfinite(w)).sum()),
                    power=int((selected & np.isfinite(w) & ~np.isfinite(p)).sum()))
    states = {str(k):int((s==k).sum()) for k in range(6)}
    states["unknown"] = excluded["unknown"]
    bins = np.full(len(w),-1)
    bins[ok] = np.floor(w[ok]/scope["width"])
    vol = np.full(len(w),np.nan)
    if len(p)>=6:
        windows = np.lib.stride_tricks.sliding_window_view(np.where(ok,p,np.nan),6)
        vol[5:] = windows.std(axis=1)
    temps = view["target"]
    delta = (temps-view["ambient"] if fields["target"]["unit"]==fields["ambient"]["unit"]=="Celsius"
             else np.full(len(w),np.nan))
    rows = []
    for k in np.unique(bins[ok]):
        mask = bins==k
        raw = distribution(p[mask])
        hr = distribution(vol[mask])
        support = raw["n"]>=scope["minimum"] and scale is not None
        rows.append(dict(bin=int(k),lo=k*scope["width"],hi=(k+1)*scope["width"],support=support,
                         raw=raw,relative=distribution(p[mask]/scale if scale else np.array([])),hour=hr,
                         stability=hr["p50"]/scale if hr["n"] and scale else None,
                         temp=distribution(temps[mask]),delta=distribution(delta[mask]),
                         vibration=distribution(view["vibration"][mask])))
    counts = dict(total=len(w),valid=int(ok.sum()),returned=len(rows),excluded=excluded,
                  states=states, state_share={k:n/len(w) for k,n in states.items()})
    return dict(scope=scope,fields=fields,reference=scale,counts=counts,bins=rows,
                evidence_id="P-"+d["dataset_id"]+"-"+digest(scope)[:10])


def aggregate(results):
    """每台每箱只投一票。按文件分列，同一机组不充当另一台机组。"""
    if len({r["scope"]["asset_id"] for r in results})<2:
        raise ValueError("NEED_DISTINCT_ASSETS")
    for key in ("farm_id","state","width","minimum","scale","wind_unit","model"):
        if len({r["scope"][key] for r in results})!=1:
            raise ValueError("INCOMPATIBLE_SCALE")
    if any(r["scope"]["scale"]!="state0_file_p95" or r["scope"]["wind_unit"]!="m/s" for r in results):
        raise ValueError("INCOMPATIBLE_SCALE")
    maps = [{b["bin"]:b for b in r["bins"]} for r in results]
    all_bins = sorted(set.union(*(set(m) for m in maps)))
    common = [k for k in all_bins if all(m.get(k,{}).get("support") for m in maps)]
    stable = [k for k in common if all(m[k]["hour"]["n"]>=r["scope"]["minimum"] for m,r in zip(maps,results))]
    summary = []
    for m,r in zip(maps,results):
        n = sum(m[k]["raw"]["n"] for k in common)
        valid = r["counts"]["valid"]
        summary.append(dict(dataset_id=r["scope"]["dataset_id"],common_n=n,unmatched=valid-n,
                            coverage=n/valid if valid else None,
                            relative=fmean(m[k]["relative"]["p50"] for k in common) if common else None,
                            stability=fmean(m[k]["stability"] for k in stable) if stable else None))
    differences = []
    for i,other in enumerate(maps[1:],1):
        if results[i]["scope"]["asset_id"]==results[0]["scope"]["asset_id"]:
            continue
        diff = [maps[0][k]["relative"]["p50"]-other[k]["relative"]["p50"] for k in common]
        differences.append(dict(other=i,values=diff,mean=fmean(diff) if diff else None))
    return dict(summary=summary,common=common,stable=stable,differences=differences,all_bins=all_bins,
                reason=None if common else "没有共同且达标的风速箱，拒绝排名。",absolute_ranking=None)
