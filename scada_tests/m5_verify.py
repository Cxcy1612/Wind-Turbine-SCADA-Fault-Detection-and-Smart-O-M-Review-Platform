"""不导入估计器。按冻结 CSV 和隔离评分 CSV 重新核算文件、机组与风场各组。"""
from collections import defaultdict
import csv
from pathlib import Path
import math
import json
import numpy as np


def verify(out):
    errors=defaultdict(list)
    seen=set()
    eligibility={}
    with (out/"eligibility.csv").open(encoding="utf-8-sig") as f:
        for r in csv.DictReader(f):
            eligibility[r["dataset_id"]]=r
    models=json.loads((out/"models.json").read_text("utf8"))
    count=scored=0
    with (out/"estimates.csv").open(encoding="utf-8-sig") as fe,(out/"truth.csv").open(encoding="utf-8-sig") as ft:
        e,t=csv.reader(fe),csv.reader(ft)
        next(e)
        next(t)
        for a,b in zip(e,t,strict=True):
            assert a[:4]==b[:4]
            uid,mode,index,stamp=a[:4]
            r=eligibility[uid]
            assert a[-1]==models[uid]["model_version"]
            assert (a[8]=="True")==bool(a[7])
            assert (uid,mode,index) not in seen
            seen.add((uid,mode,index))
            count+=1
            names=["median","hold","pair","multi"]
            if mode=="channel":
                assert not a[5]
                names.remove("hold")
            y=dict(zip(("median","hold","pair","multi"),a[4:8]))
            valid=bool(b[4]) and all(y[k] for k in names)
            assert valid==(b[5]=="True")
            if not valid:
                continue
            scored+=1
            for k in names:
                errors[(uid,mode,k)].append(abs(float(y[k])-float(b[4])))
    comparisons=0
    with (out/"metrics.csv").open(encoding="utf-8-sig") as f:
        for m in csv.DictReader(f):
            uids=[u for u,r in eligibility.items() if r["farm"]==m["farm"] and
                  m["asset"] in ("*",r["asset"]) and m["file"] in ("*",u)]
            x=np.array([v for u in uids for v in errors[u,m["mode"],m["method"]]])
            baseline=sum(sum(errors[u,m["mode"],"median"]) for u in uids)
            assert len(x)==int(m["n"])
            if len(x):
                assert math.isclose(x.mean(),float(m["mae"]),abs_tol=1e-10)
                assert math.isclose(math.sqrt(np.mean(x*x)),float(m["rmse"]),abs_tol=1e-10)
                assert math.isclose(np.quantile(x,.95),float(m["p95"]),abs_tol=1e-10)
                if baseline:
                    assert math.isclose(1-sum(x)/baseline,float(m["improvement"]),abs_tol=1e-10)
                else:
                    assert not m["improvement"]
            comparisons+=1
    bins=defaultdict(dict)
    with (out/"bins.csv").open(encoding="utf-8-sig") as f:
        for row in csv.DictReader(f):
            if int(row["raw_n"])>=int(row["minimum"]):
                bins[row["dataset_id"]][row["bin"]]=float(row["raw_p50"])/float(row["reference"])
    a,b=bins.values()
    common=a.keys()&b.keys()
    diff=sum(a[k]-b[k] for k in common)/len(common)
    assert math.isclose(diff,json.loads((out/"comparison.json").read_text("utf8"))["differences"][0]["mean"],abs_tol=1e-12)
    pre,post=[json.loads((out/("raw-"+key+".json")).read_text("utf8")) for key in ("before","after")]
    assert pre==post and set(pre)==set(eligibility)
    return dict(raw_unchanged=len(pre),rows=count,scored=scored,metric_groups=comparisons,common=len(common),difference=diff)


if __name__=="__main__":
    import sys
    print(verify(Path(sys.argv[1])))
