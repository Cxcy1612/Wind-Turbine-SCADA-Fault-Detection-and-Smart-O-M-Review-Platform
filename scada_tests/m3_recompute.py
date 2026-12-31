"""独立复算，只读交付的 CSV 和切分清单。刻意不导入模型、聚合或 Web 模块。"""
from collections import defaultdict
import csv
from datetime import datetime,timedelta
import json
import math
from pathlib import Path
import sys


class Sample:
    def __init__(self):
        self.n=self.true=self.base=self.ridge=self.common=self.single=0
        self.abs=[0.,0.,0.]
        self.sq=[0.,0.,0.]

    def add(self,b,r,y):
        self.n+=1
        self.true+=y is not None
        self.base+=b is not None
        self.ridge+=r is not None
        if y is None or b is None:
            return
        self.single+=1
        self.common+=r is not None
        for i,p in enumerate((b,r,b)):
            if i==2 or r is not None:
                self.abs[i]+=abs(p-y)
                self.sq[i]+=(p-y)**2

    def result(self):
        v=dict(candidates=self.n,baseline=self.base,ridge=self.ridge,truth=self.true,common=self.common,
               coverage=self.common/self.n,baseline_scored=self.single)
        for i,k in enumerate(("baseline","ridge","baseline_all")):
            n=self.single if i==2 else self.common
            v[k+"_mae"]=self.abs[i]/n if n else None
            v[k+"_rmse"]=math.sqrt(self.sq[i]/n) if n else None
        v["improvement"]=1-self.abs[1]/self.abs[0] if self.abs[0] else None
        return v


def check(expected,record):
    for k,v in expected.items():
        x=record[k]
        if v is None:
            assert x is None,k
        else:
            assert math.isclose(x,v,rel_tol=1e-10,abs_tol=1e-11),(k,x,v)


def verify(folder):
    def load(name):
        return json.loads((folder/name).read_text("utf8"))
    split=load("splits.json")["files"]
    summary=load("summary.json")
    file=defaultdict(Sample)
    asset=defaultdict(Sample)
    totals=defaultdict(Sample)
    num=lambda s:float(s) if s!="" else None
    count=0
    with (folder/"points.csv").open(encoding="utf8",newline="") as f:
        for row in csv.DictReader(f):
            uid=row["dataset_id"]
            spec=split[uid]
            for k in ("data_version","farm_id","asset_id"):
                assert row[k]==spec[k]
            farm,unit,h=row["farm_id"],row["asset_id"],int(row["horizon"])
            assert h in (10,30,60)
            p=spec["plan"]
            origin=datetime.fromisoformat(row["origin"])
            target=datetime.fromisoformat(row["target"])
            sample=file[uid,h]
            assert origin==datetime.fromisoformat(p["evaluation_start"])+timedelta(minutes=10*sample.n)
            assert target==origin+timedelta(minutes=h)
            b,r,y=map(num,(row["baseline"],row["ridge"],row["actual"]))
            assert (y is None)==(row["target_status"]!="observed")
            assert (b is None)==(row["origin_status"]!="observed")
            if target>=datetime.fromisoformat(p["end"]):
                assert y is None and row["target_status"]=="after_end"
            for name,v in (("baseline",b),("ridge",r)):
                assert num(row[name+"_ae"])==(None if v is None or y is None else abs(v-y))
            for bucket in (sample,asset[farm,unit,h],totals[h]):
                bucket.add(b,r,y)
            count+=1
    assert len(file)==len(summary["files"])==3*sum(not d["plan"]["reason"] for d in split.values())
    files=[]
    for row in summary["files"]:
        uid,h=row["dataset_id"],row["horizon"]
        p=split[uid]["plan"]
        data=file[uid,h].result()
        assert data["candidates"]==p["length"]-p["eval_start"]
        check(data,row)
        files.append(dict(dataset_id=uid,horizon=h,**data))
    assert len(asset)==len(summary["assets"])
    units=[]
    for row in summary["assets"]:
        farm,unit,h=row["farm_id"],row["asset_id"],row["horizon"]
        data=asset[farm,unit,h].result()
        check(data,row)
        units.append(dict(farm_id=farm,asset_id=unit,horizon=h,**data))
    macros=[]
    for row in summary["overall"]+summary["farms"]:
        farm,h=row["farm_id"],row["horizon"]
        group=[v for v in units if v["horizon"]==h and (not farm or v["farm_id"]==farm)]
        gain=[u["improvement"] for u in group if u["improvement"] is not None]
        m=dict(macro=math.fsum(gain)/len(gain) if gain else None,included=len(gain),excluded=len(group)-len(gain))
        for k in ("candidates","common","truth","ridge","baseline","baseline_scored"):
            m[k]=sum(u[k] for u in group)
        check(m,row)
        macros.append(dict(farm_id=farm,horizon=h,**m))
    return dict(status="pass",rows=count,files=files,assets=units,macro=macros)


if __name__=="__main__":
    print(json.dumps(verify(Path(sys.argv[1])),ensure_ascii=False,indent=2))
