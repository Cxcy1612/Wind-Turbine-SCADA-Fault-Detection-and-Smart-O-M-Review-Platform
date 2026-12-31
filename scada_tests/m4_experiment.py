"""固定方案的 M3 误差诊断和 M4 配对实验。只读上一轮逐点存档和本地 M0 投影。"""
import csv
import itertools
import json
from collections import defaultdict
from time import perf_counter as clock
import tracemalloc

import numpy as np

from .m3_batch import PROJECT, start, save, csv_rows
from src.scada.catalog import Catalog
from src.scada.forecast import plan_for, at, features, infer
from src.scada.similarity import pool, grid, retrieve, VERSION
import psutil

ARCHIVE = PROJECT/"reports/scada/20261230_160347_126675_m3"
NAMES=("Persistence","Ridge","Similarity","DTW")
H=(10,30,60)
STRIDE=36
POLICY=dict(start="first evaluation grid in each file",step=STRIDE,window=36,channels="power",
            candidate_stride=42,follow=6,recall=16,limit=5,band=3,version=VERSION,
            volatility="std of 36 trailing power readings vs training-only Q25/Q75",
            comparison="all four forecasts and observed target finite; no status filter")


def group(collect,farm,unit,h,regime,block):
    for a,b in [(farm,unit),(farm,"*"),("*","*")]:
        collect[a,b,h,regime].append(block)


def summarize(col,names,diagnostic=False):
    rows=[]
    for (farm,unit,h,regime),parts in sorted(col.items()):
        # 各机组保持原始量纲。跨机组误差以各文件训练功率标准差为单位。
        block=np.concatenate(parts)
        scale=block[:,0] if unit=="*" else np.ones(len(block))
        avail=np.isfinite(block[:,2:])
        valid=np.isfinite(block).all(1)&(scale>0)
        samples=block[valid]
        error=np.abs(samples[:,2:]-samples[:,1:2])/scale[valid,None]
        n=len(error)
        for i,name in enumerate(names):
            d=dict(farm=farm,asset=unit,horizon=h,regime=regime,method=name,
                   scale="train_sd" if unit=="*" else "source",candidates=len(block),
                   predictions=int(avail[:,i].sum()),coverage=float(avail[:,i].mean()),
                   common=n,common_rate=n/len(block),mae=None,rmse=None,p50=None,p90=None,p95=None,p99=None,
                   gain=None,wins=0,ties=0,losses=0,mean_abs_delta=None,mean_sq_delta=None,
                   top5_sq_delta=None,rest_sq_delta=None)
            if n:
                a,b=error[:,i],error[:,0]
                win=a<b-1e-12
                lose=a>b+1e-12
                # 事后分解相同起点上的平方误差差额，不能用该分组挑检索样本。
                tail=b>=np.quantile(b,.95)
                delta=a*a-b*b
                d.update(mae=float(a.mean()),rmse=float(np.sqrt((a**2).mean())),
                         gain=float(1-a.mean()/b.mean()) if b.mean() else None,
                         wins=int(win.sum()),ties=int((~win&~lose).sum()),losses=int(lose.sum()),
                         mean_abs_delta=float((a-b).mean()),mean_sq_delta=float(delta.mean()),
                         top5_sq_delta=float(delta[tail].sum()/n),rest_sq_delta=float(delta[~tail].sum()/n))
                d.update(zip(("p50","p90","p95","p99"),map(float,np.quantile(a,[.5,.9,.95,.99]))))
            rows.append(d)
    return rows


def median_after(arr, frozen):
    # 绝不根据续段补选排名靠后的候选。仅对已有实测的同一目标格取中位数。
    if not frozen:
        return [None]*3
    loc=np.array([m["index"] for m in frozen])[:,None]+35+np.array([1,3,6])
    return [float(np.median(y[np.isfinite(y)])) if np.isfinite(y).any() else None for y in arr[loc,0].T]


def audit(d,arr,p):
    rows=[]
    for n,c in itertools.product([36,144],[1,2]):
        mask=np.isfinite(arr[:,:c]).all(1)
        windows=np.convolve(mask.astype(int),np.ones(n,dtype=int),"valid")==n
        starts,_=pool(arr,n,c)
        before=np.searchsorted(starts+n+6,np.arange(len(windows)),side="right")
        eligible=windows&(before>0)
        reason=p["reason"] or ("风速未核实" if c==2 and not d["schema"]["wind_verified"] else
                              "无连续查询与更早候选" if not eligible.any() else "")
        # 每个文件、两种窗口及通道各选评估段首个连续可检索格进行边界核验。
        selected=np.flatnonzero(eligible & (np.arange(len(windows))+n-1>=p["eval_start"]))
        probe=dict(sample=None,checked=0,self_count=0,overlap=0,future=0,gap=0)
        if len(selected):
            q=int(selected[0])
            a,b,_,_,_=retrieve(arr,q+n-1,n,c)
            probe["sample"]=at(p,q+n-1)
            for method in (a,b):
                spans=set()
                for match in method:
                    s=match["index"]
                    span=set(range(s,s+n+6))
                    probe["checked"]+=1
                    probe["self_count"]+=int(s==q)
                    probe["overlap"]+=int(bool(spans&span) or s+n>q)
                    probe["future"]+=int(s+n+6>q)
                    probe["gap"]+=int(not windows[s])
                    spans.update(span)
            assert probe["checked"]>0 and not any(probe[k] for k in ("self_count","overlap","future","gap"))
        rows.append(dict(**probe,dataset=d["dataset_id"],farm=d["farm_id"],asset=d["asset_id"],
                         hours=n//6,channels=c,raw_version=d["raw_version"],step=d["step_seconds"],
                         power=d["schema"]["power"],wind=d["schema"]["wind"],status_verified=d["status_verified"],
                         gaps=d["missing_rows"],conflicts=len(d["conflicts"]),missing=int((~mask).sum()),
                         possible=len(windows),continuous=int(windows.sum()),candidates=len(starts),
                         searchable=int(eligible.sum()),reason=reason))
    return rows


def run(out):
    save(out,"policy.json",POLICY)
    def load(name):
        return json.loads((ARCHIVE/name).read_text("utf-8-sig"))
    plans=load("splits.json")["files"]
    models={x["scope"]["dataset_id"]:x["model"] for x in load("models.json")}
    previous=load("summary.json")
    for name,kind in [("assets.csv","assets"),("farms.csv","farms")]:
        with (ARCHIVE/name).open(encoding="utf-8-sig") as f:
            assert [int(row["common"]) for row in csv.DictReader(f)]==[r["common"] for r in previous[kind]]
    assert "845,040" in (ARCHIVE/"RESULTS.md").read_text("utf8")
    cat=Catalog().scan()
    assert set(cat.data_by_id)==set(models)==set(plans) and not cat.errors
    paired=defaultdict(list)
    old=defaultdict(list)
    mem=[]
    sample=[]
    queries=[]
    audits=[]
    checks=defaultdict(int)
    process=psutil.Process()
    observed=set()
    with (ARCHIVE/"points.csv").open(encoding="utf8",newline="") as f:
        for uid,records in itertools.groupby(csv.DictReader(f),key=lambda a:a["dataset_id"]):
            assert uid not in observed
            observed.add(uid)
            d=cat.data_by_id[uid]
            plan=plan_for(d)
            assert d["raw_version"]==plans[uid]["raw_version"] and plan==plans[uid]["plan"]
            model=models[uid]
            farm,unit=d["farm_id"],d["asset_id"]
            left=plan["eval_start"]
            arr=grid(d,cat.cache)
            audits.extend(audit(d,arr,plan))
            power=arr[:,0]
            sd=float(np.nanstd(power[:plan["train_stop"]]))
            assert sd>0
            vol=np.full(len(power),np.nan)
            vol[35:]=np.lib.stride_tricks.sliding_window_view(power,36).std(axis=1)
            low,high=np.nanquantile(vol[:plan["train_stop"]],[.25,.75])
            assert low<high
            table=np.full((len(power)-left,3,4),np.nan)
            table[:,:,0]=sd
            for idx,row in enumerate(records):
                i,j=divmod(idx,3)
                assert row["model_version"]==model["model_version"] and row["data_version"]==d["data_version"]
                assert int(row["horizon"])==H[j] and row["origin"]==at(plan,left+i)
                table[i,j,1:]=[row[k] or None for k in ("actual","baseline","ridge")]
            assert idx+1==len(table)*3
            checks["m3_rows"]+=idx+1
            test=vol[left:]
            for j,h in enumerate(H):
                for key,mask in (("all",np.ones(len(table),bool)),("stable",test<=low),
                                 ("volatile",test>=high),("middle",(test>low)&(test<high))):
                    if mask.any():
                        group(old,farm,unit,h,key,table[mask,j])
            # 样本按时间等间隔取，真实功率、可评分性和状态都不决定是否入选。
            for i in range(0,len(table),STRIDE):
                end=left+i
                t=at(plan,end)
                begin=clock()
                last=power[end]
                bms=(clock()-begin)*1000
                begin=clock()
                x=features(power[end-143:end+1])[-1:]
                ridge=[float(infer(x,model["fits"][str(h)]["params"])[0]) for h in H]
                rms=(clock()-begin)*1000
                assert np.allclose(last,table[i,:,2],equal_nan=True)
                assert np.allclose(ridge,table[i,:,3],equal_nan=True,atol=1e-10,rtol=0)
                begin=clock()
                a,b,cost,count,reason=retrieve(arr,end,36,1)
                total=(clock()-begin)*1000
                begin=clock()
                # 单独关闭重排计时，核对两路的第一阶段一致。
                before,_,_,_,_=retrieve(arr,end,36,1,rerank=False)
                simple=(clock()-begin)*1000
                assert before==a
                vals=[]
                timings=[]
                for stage,ranking in enumerate((a,b)):
                    seen=set()
                    for m in ranking:
                        p=m["index"]
                        checks["returned"]+=1
                        checks["self"]+=int(p==end-35)
                        checks["overlap"]+=int(bool(seen.intersection(range(p,p+42))) or p+36>end-35)
                        checks["future"]+=int(p+41>=end-35)
                        checks["gap"]+=int(not np.isfinite(power[p:p+36]).all())
                        seen.update(range(p,p+42))
                    begin=clock()
                    vals.append(median_after(arr,ranking))
                    timings.append((clock()-begin)*1000)
                queries.append(dict(farm=farm,asset=unit,dataset=uid,t=t,candidates=count,returned=len(b),
                              initial=" ".join(str(m["index"]) for m in a),final=" ".join(str(m["index"]) for m in b),
                              reason=reason,persistence_ms=bms,ridge_ms=rms,similarity_ms=simple+timings[0],
                              dtw_ms=total+timings[1],rerank_ms=cost,sd=sd,q25=low,q75=high))
                for j,h in enumerate(H):
                    y,base,r=table[i,j,1:]
                    pred=[base,r,vals[0][j],vals[1][j]]
                    block=np.array([[sd,y,*pred]],float)
                    group(paired,farm,unit,h,"all",block)
                    sample.append(dict(farm=farm,asset=unit,dataset=uid,t=t,horizon=h,
                                  actual=y if np.isfinite(y) else None,common=bool(np.isfinite(block).all()),
                                  **{k:v if v is not None and np.isfinite(v) else None for k,v in zip(NAMES,pred)}))
            # 独立测量第一次固定起点，避免跟踪器污染耗时样本。
            def ridge_probe():
                x=features(power[left-143:left+1])[-1:]
                return [infer(x,model["fits"][str(h)]["params"]) for h in H]
            for name,func in zip(NAMES,[lambda:power[left],ridge_probe,
                    lambda:retrieve(arr,left,36,1,rerank=False),lambda:retrieve(arr,left,36,1)]):
                tracemalloc.start()
                result=func()
                peak=tracemalloc.get_traced_memory()[1]
                tracemalloc.stop()
                mem.append(dict(dataset=uid,method=name,peak_alloc_bytes=peak,rss=process.memory_info().rss))
            if len(observed)%15==0: print("files",len(observed),flush=True)
    assert observed==set(plans)
    assert checks["returned"] and not any(checks[k] for k in ("self","overlap","future","gap"))
    checks["origins"]=len(queries)
    checks["files"]=len(observed)
    save(out,"violations.json",dict(checks))
    m3=summarize(old,NAMES[:2])
    results=summarize(paired,NAMES)
    for row in previous["assets"]:
        v=next(a for a in m3 if a["farm"]==row["farm_id"] and a["asset"]==row["asset_id"]
               and a["horizon"]==row["horizon"] and a["method"]=="Ridge" and a["regime"]=="all")
        assert v["common"]==row["common"] and abs(v["mae"]-row["ridge_mae"])<1e-10
    for name,rows in [("eligibility",audits),("m3_errors",m3),("metrics",results),
                      ("points",sample),("queries",queries),("memory",mem)]:
        csv_rows(out,name+".csv",rows)
    performance=[]
    for level in ("overall","farm","asset"):
        groups=defaultdict(list)
        for q in queries:
            groups[q["farm"] if level!="overall" else "*",q["asset"] if level=="asset" else "*"].append(q)
        for (farm,unit),items in groups.items():
            ids={q["dataset"] for q in items}
            for name in NAMES:
                a=np.array([q[name.lower()+"_ms"] for q in items])
                sizes=[m["peak_alloc_bytes"] for m in mem if m["dataset"] in ids and m["method"]==name]
                performance.append(dict(farm=farm,asset=unit,method=name,origins=len(a),avg_ms=a.mean(),
                         median_ms=np.median(a),p95_ms=np.quantile(a,.95),max_peak_alloc_bytes=max(sizes)))
    csv_rows(out,"performance.csv",performance)
    save(out,"metrics.json",results)
    print(dict(checks),flush=True)


if __name__=="__main__":
    run(start("m4"))
