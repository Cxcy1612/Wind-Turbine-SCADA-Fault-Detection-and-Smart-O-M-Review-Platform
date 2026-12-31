"""M3 回归。故障注入只作用于临时副本。使用真实 CARE 时间格，不替换生产结果。"""
import csv
from datetime import timedelta
import json
from pathlib import Path
import shutil
from tempfile import TemporaryDirectory
import time
import unittest
from uuid import uuid4

from src.review_web.app import create_app
from fastapi.testclient import TestClient
from src.scada.catalog import Catalog
from src.scada.history import FILES
from src.scada.readers import digest,timestamp
from src.scada.forecast import (HORIZONS,STEP,at,features,forecast_power,history_window,plan_for,
                                prepare,reveal_forecast_actuals,scope_for,train_models)
from src.scada.backtest import diagnose,predict_grid,evaluate_forecasts,metrics
from src.paths import PROJECT
import numpy as np

OBS={}


def choose(cat):
    # 仅演示选择首个完整可复算点。批处理从不使用这个筛选。
    files=sorted((d for d in cat.data_by_id.values() if d["farm_id"]=="C"),
                 key=lambda d:(not (d["dataset_id"]=="C-1" and d["asset_id"]=="53"),int(d["dataset_id"][2:])))
    excluded=[]
    for d in files:
        plan=plan_for(d)
        if not plan["reason"]:
            tape=prepare(d,cat.cache,plan)
            for i in range(plan["eval_start"],len(tape)-6):
                if i>=143 and all(np.isfinite(tape["power"][i-143:i+1])) and all(
                        np.isfinite(tape["power"][i+k]) for k in (1,3,6)):
                    return d,at(plan,i),excluded
        excluded.append((d["dataset_id"],plan["reason"] or "NO_COMPLETE_EXAMPLE"))
    raise ValueError("缺少可演示的 C 场记录")


def copy_source(cat,root,d,cutoff,variant):
    """逐行构造临时原始 CSV。保留真正宽表、原时间戳和切分标签，禁止写源文件。"""
    farm="Wind Farm "+d["farm_id"]
    data=root/cat.data.relative_to(PROJECT)
    dest=data/farm/"datasets"
    dest.mkdir(parents=True)
    for f in ("README.txt","README.md",farm+"/feature_description.csv",farm+"/event_info.csv"):
        if (cat.data/f).is_file():
            shutil.copyfile(cat.data/f,data/f)
    archive=root/FILES["offline"]
    archive.parent.mkdir(parents=True)
    shutil.copyfile(PROJECT/FILES["offline"],archive)
    if variant in ("mask","perturb"):
        path=data/farm/"event_info.csv"
        with path.open("r",encoding="utf-8-sig",newline="") as f:
            rows=list(csv.reader(f,delimiter=";"))
        for r in rows[1:]:
            r[1]="" if variant=="mask" else ("normal" if r[1]=="anomaly" else "anomaly")
            r[-1]="" if variant=="mask" else "REVERSED_IN_TEST"
        with path.open("w",encoding="utf8",newline="") as f:
            csv.writer(f,delimiter=";").writerows(rows)
    name=d["dataset_id"].split("-")[1]+".csv"
    with (cat.data/farm/"datasets"/name).open("rb") as src,(dest/name).open("xb") as out:
        head=src.readline()
        out.write(head)
        fields=head.decode("utf-8-sig").strip().split(";")
        idx=[fields.index(k) for k in (d["schema"]["power"],d["schema"]["wind"],"status_type_id")]
        for line in src:
            ts=line.split(b";",1)[0].decode().replace(" ","T")
            if ts>cutoff:
                if variant=="delete" and timestamp(ts)==timestamp(cutoff)+3*STEP:
                    continue
                if variant in ("mask","perturb"):
                    cells=line.split(b";")
                    for i,v in zip(idx,(b"0.88881",b"4.12345",b"5")):
                        cells[i]=b"" if variant=="mask" else v
                    line=b";".join(cells)
            out.write(line)
    return archive,dest/name


def trial(root,folder,uid,t,locked):
    cat=Catalog(root,folder).scan()
    d=cat.data_by_id[uid]
    p=plan_for(d)
    assert p==locked
    tape=prepare(d,folder,p)
    fit=train_models(tape["power"][:p["train_stop"]],p)
    cal=diagnose(tape["power"][:p["eval_start"]],p,fit)
    inputs=history_window(tape,p,t)
    pred=forecast_power(inputs,fit)
    frozen=digest([inputs,fit,cal,pred])
    actual=reveal_forecast_actuals(tape,p,pred["points"])
    assert frozen==digest([inputs,fit,cal,pred])
    return dict(frozen=frozen,model=fit["model_version"],input=inputs,pred=pred,calibration=cal,
                actual=actual,version=d["data_version"],archive=cat.history.get_offline_prediction(d["event_id"])["status"])


class Forecast(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat=Catalog().scan()
        cls.d,cls.t,skipped=choose(cls.cat)
        cls.p=plan_for(cls.d)
        cls.tape=prepare(cls.d,cls.cat.cache,cls.p)
        cls.m=train_models(cls.tape["power"][:cls.p["train_stop"]],cls.p)
        OBS["selection"]=dict(file=cls.d["dataset_id"],asset=cls.d["asset_id"],t=cls.t,excluded=skipped)

    def test_01_cold_hot_raw_and_archive(self):
        with TemporaryDirectory() as tmp:
            cases={}
            for name in ("original","mask","perturb","delete"):
                folder=Path(tmp)/name
                proj=folder/"cache"
                archive,_=copy_source(self.cat,folder,self.d,self.t,name)
                cold=trial(folder,proj,self.d["dataset_id"],self.t,self.p)
                hot=trial(folder,proj,self.d["dataset_id"],self.t,self.p)
                self.assertEqual(cold,hot)
                cases[name]=cold
                self.assertEqual(cold["frozen"],cases["original"]["frozen"])
                if name=="original":
                    with archive.open("r",encoding="utf-8-sig",newline="") as f:
                        rows=list(csv.reader(f))
                    for r in rows[1:]:
                        if r[rows[0].index("event_id")]==self.d["event_id"]:
                            r[rows[0].index("final_status")]="anomaly" if cold["archive"]=="normal" else "normal"
                    with archive.open("w",encoding="utf8",newline="") as f:
                        csv.writer(f).writerows(rows)
                    flipped=trial(folder,folder/"archive_cold",self.d["dataset_id"],self.t,self.p)
                    self.assertNotEqual(flipped["archive"],cold["archive"])
                    self.assertEqual(flipped["frozen"],cold["frozen"])
                    self.assertEqual(flipped["actual"],cold["actual"])
                    OBS["archive"]=dict(before=cold["archive"],after=flipped["archive"],same_prediction=True)
            self.assertEqual(len(set(d["version"] for d in cases.values())),4)
            self.assertTrue(all(r["actual"] is None for r in cases["mask"]["actual"]))
            self.assertNotEqual(cases["perturb"]["actual"],cases["original"]["actual"])
            a,b=cases["original"]["actual"],cases["delete"]["actual"]
            self.assertEqual([a[0],a[2]],[b[0],b[2]])
            self.assertIsNone(b[1]["actual"])
            self.assertIsNone(b[1]["ridge_ae"])
            self.assertEqual(b[1]["target"],a[1]["target"])
            OBS["raw_variants"]=cases

    def test_02_gap36_exact_t(self):
        d=self.cat.data_by_id["C-36"]
        plan=plan_for(d)
        tape=prepare(d,self.cat.cache,plan)
        g=next(g for g in d["gaps"] if g["missing"]==144)
        m=train_models(tape["power"][:plan["train_stop"]],plan)
        w=history_window(tape,plan,g["start"])
        with self.assertRaisesRegex(ValueError,"T_UNOBSERVED"):
            forecast_power(w,m)
        w=history_window(tape,plan,g["end"])
        self.assertEqual(w["observed"],1)
        pred=forecast_power(w,m)
        self.assertTrue(all(p["ridge"] is None and p["baseline"]==w["values"][-1] for p in pred["points"]))
        self.assertNotIn("停机",pred["explanation"])
        OBS["gap36"]=dict(gap=g,first_after=pred["points"])

    def test_02_zero_tail_and_conflict(self):
        indices=np.flatnonzero(self.tape["power"]==0)
        if not len(indices):
            d=self.cat.data_by_id["C-58"]
            p=plan_for(d)
            tape=prepare(d,self.cat.cache,p)
            i=np.flatnonzero(tape["power"]==0)[0]
            w=history_window(tape,p,at(p,i))
        else:
            w=history_window(self.tape,self.p,at(self.p,indices[0]))
        self.assertEqual(forecast_power(w,None)["points"][0]["baseline"],0)
        last=forecast_power(history_window(self.tape,self.p,self.d["last"]),self.m)
        self.assertTrue(all(v["actual"] is None for v in reveal_forecast_actuals(self.tape,self.p,last["points"])))
        copy=self.tape.copy()
        copy[-1]=(np.nan,3)
        p=forecast_power(history_window(copy,self.p,at(self.p,len(copy)-2)),self.m)
        self.assertEqual(reveal_forecast_actuals(copy,self.p,p["points"])[0]["reason"],"同刻冲突")

    def test_03_boundaries_and_direct_ridge(self):
        p=self.p
        y=self.tape["power"]
        with self.assertRaisesRegex(ValueError,"TRAIN_CUTOFF"):
            train_models(y,p)
        before=history_window(self.tape,p,at(p,p["train_stop"]-2))
        self.assertIsNone(forecast_power(before,self.m)["model_version"])
        cal=diagnose(y[:p["eval_start"]],p,self.m)
        pred=predict_grid(y,p,self.m,p["eval_start"],len(y))
        scores=evaluate_forecasts(pred.tobytes(),self.tape[p["eval_start"]:],p,self.m,cal)
        train=y[:p["train_stop"]]
        x=features(train)
        for j,h in enumerate(HORIZONS,1):
            k=h//10
            fit=self.m["fits"][str(h)]
            self.assertLessEqual(fit["last_label"],p["train_cutoff"])
            self.assertLessEqual(cal[str(h)]["last_label"],p["calibration_cutoff"])
            good=np.isfinite(x[:-k,0]) & np.isfinite(train[k:])
            self.assertEqual(fit["n"],int(good.sum()))
            a,b=x[:-k][good],train[k:][good]
            # 另用增广最小二乘验证岭回归系数，避免复用正规方程。
            z=(a-a.mean(axis=0))/a.std(axis=0)
            f=z.shape[1]
            beta=np.linalg.lstsq(np.vstack([z,np.eye(f)]),np.r_[b-b.mean(),np.zeros(f)],rcond=None)[0]
            np.testing.assert_allclose(beta,fit["params"]["coef"],atol=1e-9)
            truth=y[p["eval_start"]+k:]
            paired=np.isfinite(pred[:-k,j]) & np.isfinite(truth)
            self.assertEqual(int(paired.sum()),scores[j-1]["common"])
            for col,key in [(0,"baseline"),(j,"ridge")]:
                self.assertAlmostEqual(float(abs(pred[:-k,col][paired]-truth[paired]).mean()),scores[j-1][key+"_mae"])
        for i in range(p["eval_start"],len(y),101):
            w=history_window(self.tape,p,at(p,i))
            if w["observed"]==144:
                r=forecast_power(w,self.m)
                self.assertEqual([s["ridge"] for s in r["points"]],pred[i-p["eval_start"],1:].tolist())
        OBS["fair"]=dict(plan=p,calibration=cal,scores=scores)

    def test_03_baseline_zero(self):
        r=metrics(dict(common=1,candidates=1,baseline_scored=1,base_sum=0,base_sq=0,
                       alone_sum=0,alone_sq=0,ridge_sum=1,ridge_sq=1))
        self.assertIsNone(r["improvement"])
        self.assertEqual((r["baseline_mae"],r["verdict"]),(0,"落后"))
        self.assertEqual(metrics(dict(r,ridge_sum=0,ridge_sq=0))["verdict"],"持平")

    def test_03_a_and_archive_limits(self):
        a=[d for d in self.cat.data_by_id.values() if d["farm_id"]=="A"]
        self.assertTrue(a and all(not d["power_ready"] and not d["status_verified"] and not plan_for(d)["reason"] for d in a))
        hist=self.cat.history
        self.assertAlmostEqual(hist.get_offline_prediction("58")["probability"],.1938,places=4)
        self.assertEqual(hist.get_streaming_episodes("58")["count"],0)
        OBS["history"]={i:hist.get_early_warning(i) for i in ("49","58")}
        self.assertFalse(OBS["history"]["49"]["detected"])
        self.assertAlmostEqual(OBS["history"]["58"]["lead_days"],8.17,places=2)

    def test_04_context_api_and_restart(self):
        with TemporaryDirectory() as tmp:
            root=Path(tmp)
            _,raw=copy_source(self.cat,root,self.d,self.t,"original")
            def app():
                return TestClient(create_app(root=root,state_dir=root/"state"))
            with app() as c:
                def session(mode):
                    return {"X-Thread-ID":c.post("/api/forecast/session",json=dict(mode=mode)).json()["thread_id"]}
                h=session("blind")
                alt=session("blind")
                scoring=session("evaluation")
                k="/api/forecast/"
                task=c.post(k+"jobs",headers=h,json=dict(dataset_id=self.d["dataset_id"],idempotency_key=uuid4().hex)).json()["task_id"]
                self.assertEqual(c.get("/api/jobs/"+task,headers=alt).status_code,404)
                c.get("/api/jobs/"+task+"/events",headers=h).raise_for_status()
                self.assertEqual(c.get("/api/jobs/"+task,headers=h).json()["status"],"completed")
                win=dict(task_id=task,dataset_id=self.d["dataset_id"],t=self.t,revision=0)
                self.assertEqual(c.post(k+"window",headers=alt,json=win).status_code,404)
                self.assertEqual(c.post(k+"window",headers=scoring,json=win).status_code,404)
                c.post(k+"window",headers=h,json=win).raise_for_status()
                q=c.post(k+"freeze",headers=h,json=dict(revision=1)).raise_for_status().json()
                url=k+"records/"+q["forecast_id"]
                self.assertEqual(c.post(k+"freeze",headers=h,json=dict(revision=1)).json(),q)
                for legacy in ("quality","datasets"):
                    self.assertEqual(c.get("/api/scada/"+legacy,headers=h).status_code,404)
                for path in ["/api/scada/history","/api/chat","/api/scada/export/csv"]:
                    self.assertEqual(c.post(path,headers=h,json={}).status_code,404)
                self.assertEqual(c.post("/api/scada/history",json=dict(session_id=h["X-Thread-ID"],farm_id="C",event_id="1")).status_code,404)
                self.assertEqual(c.get(k+"batches/"+task+"/points",headers=h).status_code,404)
                self.assertEqual(c.get("/api/jobs/"+task+"/results",headers=h).status_code,404)
                self.assertEqual(c.get(url,headers=alt).status_code,404)
                self.assertEqual(c.post(url+"/ask",headers=h,json=dict(intent="score",revision=1)).status_code,404)
                self.assertEqual(c.post(url+"/ask",headers=h,json=dict(intent="method",revision=1,end=self.d["last"])).status_code,422)
                self.assertEqual(c.post(url+"/reveal",headers=h,json=dict(confirm=False,revision=1)).status_code,409)
                cookies=dict(c.cookies)
                c.cookies.clear()
                self.assertEqual(c.get(url,headers=h).status_code,404)
                c.cookies.update(cookies)
            with app() as c:
                c.cookies.update(cookies)
                self.assertEqual(c.get(url,headers=h).raise_for_status().json(),q)
                body=dict(revision=1,confirm=True)
                r=c.post(url+"/reveal",headers=h,json=body).raise_for_status().json()
                self.assertEqual(c.post(url+"/reveal",headers=h,json=body).json(),r)
                self.assertEqual(c.get(url,headers=h).json(),q)
                c.post(k+"session",json=dict(mode="blind",thread_id=h["X-Thread-ID"])).raise_for_status()
                self.assertEqual(c.post(url+"/ask",headers=h,json=dict(intent="score",revision=1)).status_code,404)
                self.assertEqual(c.post(url+"/reveal",headers=h,json=body).json(),r)
                # 新任务、相同模型和数据。必须复用训练产物，冻结推断与第一次保持一致。
                warm=c.post(k+"jobs",headers=h,json=dict(dataset_id=self.d["dataset_id"],idempotency_key=uuid4().hex)).json()["task_id"]
                c.get("/api/jobs/"+warm+"/events",headers=h).raise_for_status()
                self.assertEqual(c.get("/api/jobs/"+warm,headers=h).json()["cache_hits"],1)
                earlier=(timestamp(self.t)-STEP).isoformat()
                c.post(k+"window",headers=h,json=dict(win,t=earlier,revision=1)).raise_for_status()
                self.assertEqual(c.get(url,headers=h).status_code,404)
                self.assertEqual(c.post(url+"/ask",headers=h,json=dict(intent="score",revision=2)).status_code,404)
                self.assertEqual(c.post(k+"freeze",headers=h,json=dict(revision=1)).status_code,409)
                new=c.post(k+"freeze",headers=h,json=dict(revision=2)).json()
                self.assertNotEqual(q["forecast_id"],new["forecast_id"])
                self.assertNotIn("actual",json.dumps(new))
                c.post(k+"window",headers=h,json=dict(win,task_id=warm,revision=2)).raise_for_status()
                warm_pred=c.post(k+"freeze",headers=h,json=dict(revision=3)).raise_for_status().json()
                self.assertEqual(warm_pred["points"],q["points"])
                self.assertEqual(warm_pred["input_version"],q["input_version"])
                with raw.open("ab") as f:
                    f.write(b"\n")
                self.assertEqual(c.post(k+"records/"+warm_pred["forecast_id"]+"/reveal",headers=h,
                                        json=dict(revision=3,confirm=True)).status_code,409)
                OBS["api"]=dict(restart=True,repeat_reveal=True,earlier=earlier,ownership="denied",stale=409)
