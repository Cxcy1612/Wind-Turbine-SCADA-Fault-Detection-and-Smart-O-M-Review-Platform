"""三场逐文件复现实验。以冻结估计和评分分表为依据作样本加权汇总。"""
from collections import defaultdict
from hashlib import sha256
import csv
import json
from statistics import fmean
import numpy as np

from .m3_batch import save,csv_rows,start,PROJECT
from src.scada.catalog import Catalog
from src.scada.profiles import describe,aggregate
from src.scada.m5_agent import run_tool
from src.scada.m5_data import COLUMNS,mapping,project,raw_path
from src.scada.virtual_sensor import SEED,VERSION
from src.scada.forecast import at
from src.scada.readers import table
from src.scada.m5_scoring import unpack
from src.review_web.m5_api import profile_rows


def manifest(catalog):
    return {k:d["raw_version"] for k,d in catalog.items()}


def fingerprint(path):
    h=sha256()
    with path.open("rb") as f:
        for block in iter(lambda:f.read(4<<20),b""):
            h.update(block)
    return h.hexdigest()


def collect(groups,d,r,estimates,scores):
    source=unpack(scores)
    assert sha256(estimates).hexdigest()==source["seal"]
    for mode,m in unpack(estimates).items():
        actual=np.asarray(source["points"][mode]["actual"],float)
        valid=np.asarray(source["points"][mode]["common"],bool)
        base=np.array(m["estimates"]["median"],float)
        for method,p in m["estimates"].items():
            a=np.array(p,float)
            err=np.abs((a-actual)[valid])
            ref=np.abs((base-actual)[valid])
            rad=m["radius"][method]
            latency=r["experiments"][mode]["metrics"][method]["us"]
            n=len(err)
            val=(err,ref,len(a),int(np.isfinite(a).sum()),int(np.isfinite(actual).sum()),
                 n if rad is not None else 0,int((err<=rad).sum()) if rad is not None else 0,
                 2*n*(rad or 0),(latency or 0)*len(a))
            for level,asset,key in (("farm","*","*"),("asset",d["asset_id"],"*"),("file",d["asset_id"],d["dataset_id"])):
                groups[level,d["farm_id"],asset,key,r["fields"]["target"]["field"],mode,method].append(val)


def grouped(groups):
    rows=[]
    for (level,farm,asset,uid,target,mode,method),items in sorted(groups.items()):
        errs,refs=map(np.concatenate,zip(*[v[:2] for v in items]))
        total,success,known,cn,hits,width,us=map(sum,zip(*[v[2:] for v in items]))
        n=len(errs)
        rows.append(dict(level=level,farm=farm,asset=asset,file=uid,target=target,mode=mode,method=method,
            files=len(items),n=n,total=total,success=success,unavailable=total-success,known=known,
            coverage=success/total if total else None,mae=float(errs.mean()) if n else None,
            rmse=float(np.sqrt((errs**2).mean())) if n else None,p95=float(np.percentile(errs,95)) if n else None,
            improvement=float(1-errs.sum()/refs.sum()) if refs.sum() else None,interval_n=cn,
            interval_coverage=hits/cn if cn else None,width=width/cn if cn else None,us=us/total if total else None))
    return rows


def export_file(folder,r,estimates,scores):
    """保留分表，外部可按 dataset_id + mode + index 连接复算，不能覆盖原始列。"""
    plan=r["scope"]["plan"]
    obs=unpack(scores)["points"]
    for mode,m in unpack(estimates).items():
        for j,i in enumerate(m["index"]):
            key=[r["scope"]["dataset_id"],mode,i,at(plan,i)]
            folder[0].writerow([*key,*[m["estimates"].get(k,[None])[j] if k in m["estimates"] else None
                              for k in ("median","hold","pair","multi")],
                              m["estimates"]["multi"][j] is not None,r["model_version"]])
            folder[1].writerow([*key,obs[mode]["actual"][j],obs[mode]["common"][j]])


def run(out):
    cat=Catalog().scan()
    source=cat.data_by_id
    before=manifest(source)
    save(out,"raw-before.json",before)
    old=json.loads((PROJECT/"reports/scada/20261230_152020_357887/catalog.json").read_text("utf8"))
    assert before=={d["dataset_id"]:d["raw_version"] for d in old["files"]} and not cat.errors
    # 附录列出全部字典条目在各文件头的实际覆盖。仅经单独核验的白名单进入定量分析。
    inventory=[]
    for farm in "ABC":
        files=[d for d in source.values() if d["farm_id"]==farm]
        rows,_=table(raw_path(files[0]).parent.parent/"feature_description.csv")
        headers=[]
        for d in files:
            with raw_path(d).open(encoding=d["encoding"]) as f:
                headers.append(set(next(csv.reader(f,delimiter=d["delimiter"]))))
        for row in rows:
            name=row["sensor_name"]
            cols=sorted(k for k in set.union(*headers) if k==name or k.startswith(name+"_"))
            inventory.append(dict(farm=farm,**row,columns="|".join(cols),files=len(files),
                                  files_with_signal=sum(bool(set(cols)&h) for h in headers)))
    csv_rows(out,"dictionary.csv",inventory)
    fields,audit,profiles,models,groups=[],[],{}, {},defaultdict(list)
    (out/"frozen").mkdir()
    with (out/"estimates.csv").open("x",encoding="utf-8-sig",newline="") as fe,(out/"truth.csv").open("x",encoding="utf-8-sig",newline="") as ft:
        w,v=csv.writer(fe),csv.writer(ft)
        key=["dataset_id","mode","index","time"]
        w.writerow([*key,"median","hold","pair","multi","is_estimated","model_version"])
        v.writerow([*key,"actual","common"])
        for i,(k,d) in enumerate(source.items()):
            m=mapping(d)
            a=project(d,cat.cache)
            state=bool(d["status_verified"])
            for role in COLUMNS:
                x=a[role]
                valid=x[np.isfinite(x)]
                fields.append(dict(dataset_id=k,asset=d["asset_id"],role=role,
                    **m.get(role,dict(field="",description="",unit="",verified=False,present=False)),
                    scale="原数据尺度，转换未核实" if role=="power" else "字典单位未核实" if "�" in m.get(role,{}).get("unit","") else "未变换",
                    valid=len(valid),missing=len(x)-len(valid),missing_rate=1-len(valid)/len(x),
                    p01=float(np.percentile(valid,1)) if len(valid) else None,
                    p99=float(np.percentile(valid,99)) if len(valid) else None,
                    dictionary=d["schema"]["dictionary"]["version"]))
            power=stable=temp=vib=False
            if state:
                p,_=run_tool(d,cat.cache,describe(d,dict(mode="profiles"),"M5"))
                profiles[k]=p
                bins=[b for b in p["bins"] if b["support"]]
                power=bool(bins)
                stable=any(b["hour"]["n"]>=30 for b in bins)
                temp=any(b["delta"]["n"]>=30 for b in bins)
                vib=any(b["vibration"]["n"]>=30 for b in bins)
            r,ms=run_tool(d,cat.cache,describe(d,dict(mode="virtual"),"M5"))
            est,score=r.pop("_blobs")
            models[k]=dict(**r,tool_ms=ms)
            (out/"frozen"/(k+".est.z")).write_bytes(est)
            (out/"frozen"/(k+".score.z")).write_bytes(score)
            collect(groups,d,r,est,score)
            export_file((w,v),r,est,score)
            audit.append(dict(dataset_id=k,farm=d["farm_id"],asset=d["asset_id"],rows=d["rows"],grid=len(a["power"]),
                step=d["step_seconds"],start=d["start"],last=d["last"],missing=d["missing_rows"],conflicts=len(d["conflicts"]),
                status_verified=state,absolute=False,relative=power,stability=stable,delta=temp,vibration=vib,
                target=m["target"]["field"],unit=r["unit"],virtual=r["counts"]["returned"]>0,
                empty=r["counts"]["empty"],reason="状态未核实，禁用对标" if not state else "仅相对尺度",
                **{mode+"_n":s["metrics"]["multi"]["n"] for mode,s in r["experiments"].items()}))
            if i%20==0:print(k,len(a["power"]),ms,flush=True)
    csv_rows(out,"fields.csv",fields)
    csv_rows(out,"eligibility.csv",audit)
    save(out,"models.json",models)
    save(out,"profiles.json",profiles)
    ref=profiles["C-1"]
    pair=next([ref,p] for p in profiles.values() if p["scope"]["farm_id"]=="C" and
              p["scope"]["asset_id"]!=ref["scope"]["asset_id"] and aggregate([ref,p])["common"])
    view=aggregate(pair)
    save(out,"comparison.json",view)
    csv_rows(out,"bins.csv",list(profile_rows(pair,view)))
    rows=grouped(groups)
    csv_rows(out,"metrics.csv",rows)
    summary=dict(files=len(source),assets=len({(r["farm"],r["asset"]) for r in audit}),rows=sum(r["rows"] for r in audit),
       qualification={k:sum(r[k] for r in audit) for k in ("relative","absolute","stability","delta","vibration","virtual")},
       seed=SEED,version=VERSION,farms=[r for r in rows if r["level"]=="farm"])
    save(out,"summary.json",summary)
    print("资格",summary["qualification"],flush=True)
    print("复查原始文件 SHA-256",flush=True)
    after={k:fingerprint(raw_path(d)) for k,d in source.items()}
    save(out,"raw-after.json",after)
    assert before==after
    return summary


if __name__=="__main__":
    run(start("m5"))
