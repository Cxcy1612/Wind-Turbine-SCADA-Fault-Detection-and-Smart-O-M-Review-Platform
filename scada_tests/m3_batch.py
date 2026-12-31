"""一次真实 M2 全量回测。临时库，固定切分在运行前落盘，先取消、继续，再强退并续接。"""
import csv
from datetime import datetime
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from uuid import uuid4

from .m2_restart import backend, data_frames
from .m3_recompute import verify
from src.paths import PROJECT
from src.scada.catalog import Catalog
from src.scada.forecast import POLICY, plan_for, scope_for, VERSION
from src.scada.backtest import METHOD


def save(folder,name,obj):
    with (folder/name).open("x",encoding="utf8") as f:
        json.dump(obj,f,ensure_ascii=False,indent=2,allow_nan=False)


def csv_rows(folder,name,data):
    with (folder/name).open("x",encoding="utf-8-sig",newline="") as f:
        writer=csv.DictWriter(f,fieldnames=list(data[0]))
        writer.writeheader()
        writer.writerows(data)


def start(label="m3"):
    out=PROJECT/"reports/scada"/datetime.now().strftime("%Y%m%d_%H%M%S_%f_"+label)
    out.mkdir()
    print(out,flush=True)
    return out


def run_batch(out):
    cat=Catalog().scan()
    summary=cat.summary()
    m0=PROJECT/"reports/scada/20261230_152020_357887/catalog.json"
    old={d["dataset_id"]:d["raw_version"] for d in json.loads(m0.read_text("utf8"))["files"]}
    now={k:d["raw_version"] for k,d in cat.data_by_id.items()}
    changed=sorted(k for k in old.keys()|now.keys() if old.get(k)!=now.get(k))
    files={k:dict(**scope_for(d),plan=plan_for(d),raw_version=d["raw_version"]) for k,d in cat.data_by_id.items()}
    save(out,"splits.json",dict(files=files,changed_since_m0=changed,summary=summary,errors=cat.errors,
            policy=POLICY,model=VERSION,method=METHOD,command="powershell -File .\\run_review_web.ps1 -Action Forecast"))
    print("M0",summary,changed,flush=True)
    assert not cat.errors and not changed and len(files)==95
    with TemporaryDirectory(prefix="m3-backtest-") as tmp:
        with backend(Path(tmp),crash=True) as (c,pid):
            thread=c.post("forecast/session",json={"mode":"evaluation"}).raise_for_status().json()["thread_id"]
            h={"X-Thread-ID":thread}
            params={"idempotency_key":uuid4().hex}
            task=c.post("forecast/jobs",headers=h,json=params).raise_for_status().json()["task_id"]
            path="jobs/"+task
            with c.stream("GET",path+"/events",headers=h) as r:
                for event in data_frames(r):
                    if event["completed"]>=2:
                        break
            cancel=c.post(path+"/cancel",headers=h).raise_for_status().json()
            assert cancel["status"]=="cancelled" and cancel["counts"]["completed"]>0
            resumed=c.post(path+"/resume",headers=h).raise_for_status().json()
            assert resumed["run_id"]!=cancel["run_id"]
            with c.stream("GET",path+"/events",headers={**h,"Last-Event-ID":str(resumed["revision"])}) as r:
                for event in data_frames(r):
                    if event["completed"]>=cancel["counts"]["completed"]+2:
                        break
            cursor=event["event_id"]
            before=c.get(path,headers=h).raise_for_status().json()
            done={f["dataset_id"]:f["attempt"] for f in before["files"] if f["status"]=="completed"}
            assert 0<len(done)<before["total"]
            cookie=dict(c.cookies)
        with backend(Path(tmp)) as (c,newpid):
            c.cookies.update(cookie)
            with c.stream("GET",path+"/events",headers={**h,"Last-Event-ID":str(cursor)}) as r:
                replay=list(data_frames(r))
            last=c.get(path,headers=h).raise_for_status().json()
            save(out,"batch-job.json",last)
            assert last["status"]=="completed",last["counts"]
            assert last["recovered"] and last["run_id"]!=before["run_id"]
            assert all(f["attempt"]==done[f["dataset_id"]] for f in last["files"] if f["dataset_id"] in done)
            assert [v["event_id"] for v in replay]==list(range(cursor+1,last["revision"]+1))
            save(out,"recovery.json",dict(status="pass",cancelled_after=cancel["counts"]["completed"],
                same_task=task,initial=cancel["run_id"],resumed=resumed["run_id"],restarted=last["run_id"],
                reused=len(done),sse_replayed=len(replay),completed=last["counts"]["completed"],pids=[pid,newpid]))
            url="forecast/batches/"+task
            result=c.get(url,headers=h).raise_for_status().json()
            assistant=c.get(url+"/ask",headers=h).raise_for_status().json()
            assert assistant["overall"]==result["overall"]
            save(out,"summary.json",result)
            save(out,"assistant.json",assistant)
            print(assistant["answer"],flush=True)
            import sqlite3
            with sqlite3.connect(Path(tmp)/"tasks-v1.sqlite3") as db:
                raw=[json.loads(row[0]) for row in db.execute("""SELECT a.payload FROM analysis_results a
                   JOIN job_files f USING(result_id) WHERE task_id=? ORDER BY f.ordinal""",(task,))]
            db.close()
            for item in raw:
                spec=item["scope"]
                plan=files[spec["dataset_id"]]["plan"]
                assert spec["plan"]==plan
                for k,fit in item["model"]["fits"].items():
                    assert not fit["last_label"] or fit["last_label"]<=plan["train_cutoff"]
                    cal=item["calibration"][k]
                    assert not cal["last_label"] or cal["last_label"]<=plan["calibration_cutoff"]
            save(out,"models.json",raw)
            by_file={r["scope"]["dataset_id"]:r for r in raw}
            audit=[]
            for row in result["files"]:
                item=by_file[row["dataset_id"]]
                audit.append({**row,**item["audit"],"power":item["scope"]["power"],"unit":item["scope"]["unit"],
                              "model_version":item["model"]["model_version"]})
            csv_rows(out,"eligibility.csv",audit)
            csv_rows(out,"assets.csv",result["assets"])
            csv_rows(out,"farms.csv",result["farms"])
            with c.stream("GET",url+"/points",headers=h,timeout=120) as response, (out/"points.csv").open("xb") as f:
                response.raise_for_status()
                for block in response.iter_bytes():
                    f.write(block)
    independent=verify(out)
    save(out,"recomputed.json",independent)
    print("CSV",independent["rows"],"OK",flush=True)
    return result


if __name__=="__main__":
    run_batch(start("m3_batch"))
