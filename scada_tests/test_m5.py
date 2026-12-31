"""使用本地真实投影。负向测试只修改内存副本和临时库。"""
from copy import deepcopy
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4

from .m2_restart import backend,data_frames
import httpx
import numpy as np
from src.scada.catalog import Catalog
from src.scada.m5_data import project,mapping
from src.scada.m5_scoring import unpack,score,export_rows
from src.scada.m5_agent import run_tool
from src.scada.virtual_sensor import inputs,freeze,predict,MODES
from src.scada.forecast import position
from src.scada.profiles import aggregate,describe
from src.scada.jobs import cache_key
from src.retrieval.evidence_gate import check_m5

OBS={}


class M5(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        c=Catalog().scan()
        cls.cat=c
        cls.files=c.data_by_id
        def run(uid,mode):
            d=cls.files[uid]
            return run_tool(d,c.cache,describe(d,dict(mode=mode),"test"))[0]
        cls.pair=[run(k,"profiles") for k in ("C-1","C-4")]
        cls.v=run("C-1","virtual")
        cls.a=project(cls.files["C-1"],c.cache)
        cls.plan=cls.v["scope"]["plan"]

    def test_01_equal_boxes(self):
        view=aggregate(self.pair)
        rows=[]
        for r in self.pair:
            a=project(self.files[r["scope"]["dataset_id"]],self.cat.cache)
            p,w,s=a["power"],a["wind"],a["status"]
            scale=np.nanpercentile(p[s==0],95)
            row={}
            for k in range(int(np.nanmax(w)*2)+1):
                x=p[(s==0)&(w>=k/2)&(w<(k+1)/2)&np.isfinite(p)]
                if len(x)>=30:
                    row[k]=np.median(x)/scale
            rows.append(row)
            c=r["counts"]
            self.assertEqual(c["valid"]+sum(c["excluded"].values()),c["total"])
        shared=sorted(rows[0].keys()&rows[1].keys())
        self.assertEqual(shared,view["common"])
        diff=float(np.mean([rows[0][k]-rows[1][k] for k in shared]))
        self.assertAlmostEqual(diff,view["differences"][0]["mean"],12)
        OBS["equal"]=dict(common=len(shared),recomputed=diff,summary=view["summary"])

    def test_01_swap(self):
        f=lambda p:aggregate(p)["differences"][0]["mean"]
        self.assertAlmostEqual(f(self.pair),-f(self.pair[::-1]),14)

    def test_01_disjoint(self):
        a,b=deepcopy(self.pair)
        a["bins"]=[x for x in a["bins"] if x["lo"]<6]
        b["bins"]=[x for x in b["bins"] if x["lo"]>=6]
        r=aggregate([a,b])
        self.assertTrue(r["reason"])
        self.assertIsNone(r["differences"][0]["mean"])

    def test_01_unit_and_state(self):
        for k in ("scale","wind_unit","farm_id","state","model"):
            a,b=deepcopy(self.pair)
            b["scope"][k]="unknown"
            with self.assertRaises(ValueError):aggregate([a,b])
        with self.assertRaises(ValueError):describe(self.files["A-0"],dict(mode="profiles"),"test")

    def test_02_masks(self):
        x=unpack(self.v["_blobs"][0])
        for m,n in MODES.items():
            idx=np.asarray(x[m]["index"])
            self.assertTrue((idx>=self.plan["eval_start"]).all())
            self.assertTrue((np.diff(idx)>0).all())
            if n:
                self.assertTrue((np.diff(idx.reshape(-1,n),axis=1)==1).all())
                expected=np.repeat(self.a["target"][idx[::n]-1],n)
                np.testing.assert_array_equal(x[m]["estimates"]["hold"],expected)
            else:
                self.assertNotIn("hold",x[m]["estimates"])
                self.assertEqual(len(idx),self.plan["length"]-self.plan["eval_start"])
        self.assertLess(self.plan["train_stop"],self.plan["eval_start"])
        OBS["mask_counts"]={m:len(v["index"]) for m,v in x.items()}

    def test_02_hidden_truth(self):
        original=unpack(self.v["_blobs"][0])
        for mode in original:
            a=dict(self.a,target=self.a["target"].copy())
            idx=original[mode]["index"]
            a["target"][idx]+=100
            blob,model,cost=freeze(a,self.v["features"],self.plan)
            self.assertEqual(original[mode],unpack(blob)[mode])
            metrics,_=score(blob,a["target"],self.plan,cost)
            self.assertGreater(metrics[mode]["metrics"]["multi"]["mae"],50)

    def test_02_channel_has_no_target(self):
        from src.scada.virtual_sensor import simulate
        x=np.column_stack([self.a[k] for k in self.v["features"]])[self.plan["eval_start"]:]
        model=self.v["model"]
        ix,_,pred,_=simulate(x,None,None,0,model["median"],model["fits"])
        self.assertNotIn("hold",pred)
        self.assertEqual(len(ix),len(x))
        np.testing.assert_allclose(pred["multi"],np.array(unpack(self.v["_blobs"][0])["channel"]["estimates"]["multi"],float))

    def test_02_no_alias(self):
        d=self.files["C-1"]
        fields=mapping(d)
        self.assertEqual(fields["target"]["field"],"sensor_18_avg")
        self.assertNotIn("target",inputs(fields))
        fields["rotor"]["field"]="sensor_18_min"
        with self.assertRaises(ValueError):inputs(fields)
        a={**self.a,**{"sensor_18_"+k:self.a["target"]*10 for k in ("min","std","avg","max","alias")}}
        self.assertEqual(freeze(a,self.v["features"],self.plan)[0],self.v["_blobs"][0])

    def test_02_cache_gate(self):
        v=deepcopy(self.v)
        s=v["scope"]
        self.assertTrue(check_m5(v,s))
        for k in ("data_version","model","algorithm"):
            changed=dict(s,**{k:"new"})
            self.assertNotEqual(cache_key(("owner","thread"),s),cache_key(("owner","thread"),changed))
            self.assertFalse(check_m5(v,changed))
        v["experiments"]["channel"]["metrics"]["hold"]={}
        self.assertFalse(check_m5(v,s))

    def test_03_empty(self):
        p,_=predict(np.full((5,len(self.v["features"])),np.nan),42.,self.v["model"]["fits"],np.ones(5))
        for y in p.values():self.assertTrue(np.isnan(y).all())

    def test_03_gap36(self):
        d=self.files["C-36"]
        scope=describe(d,dict(mode="virtual"),"test")
        r,_=run_tool(d,self.cat.cache,scope)
        gap=next(x for x in d["gaps"] if x["missing"]==144)
        start=position(scope["plan"],gap["start"])
        rows=[x for x in export_rows(r,*r["_blobs"]) if start<=x["index"]<start+gap["missing"]]
        self.assertEqual(len(rows),3*144)
        self.assertTrue(all(not x["is_estimated"] and x["estimate"] is None and x["actual"] is None and not x["scored"] for x in rows))
        OBS["gap36"]=dict(**gap,records=len(rows),estimated=0,scored=0)

    def test_03_read_only(self):
        from src.scada.similarity import grid
        d=self.files["C-1"]
        before=grid(d,self.cat.cache).copy()
        self.assertFalse(self.a["target"].flags.writeable)
        run_tool(d,self.cat.cache,self.v["scope"])
        np.testing.assert_equal(before,grid(d,self.cat.cache))
        self.assertTrue(np.allclose(before[:,0],self.a["power"],equal_nan=True))

    def test_04_sessions(self):
        with TemporaryDirectory() as tmp,backend(Path(tmp)) as (c,_):
            def new(mode):
                thread=c.post("m5/session",json=dict(mode=mode)).raise_for_status().json()["thread_id"]
                return {"X-Thread-ID":thread}
            h,other=new("virtual"),new("virtual")
            params=dict(dataset_ids=["C-1"],idempotency_key=uuid4().hex)
            task=c.post("m5/jobs",headers=h,json=params).raise_for_status().json()["task_id"]
            self.assertTrue(c.post("m5/jobs",headers=h,json=params).json()["duplicate"])
            with c.stream("GET","jobs/"+task+"/events",headers=h) as r:list(data_frames(r))
            path="m5/"+task
            self.assertEqual(c.get(path+"/result",headers=h).json()["files"][0]["frozen"],self.v["frozen"])
            with httpx.Client(base_url=c.base_url,trust_env=False) as stranger:
                for client,head in ((c,other),(stranger,h)):
                    for p in (path+"/result",path+"/points","jobs/"+task+"/events"):
                        self.assertIn(client.get(p,headers=head).status_code,(403,404))
                    self.assertIn(client.post(path+"/ask",json=dict(query="温度"),headers=head).status_code,(403,404))
            params["idempotency_key"]=uuid4().hex
            new_id=c.post("m5/jobs",headers=h,json=params).json()["task_id"]
            with c.stream("GET","jobs/"+new_id+"/events",headers=h) as stream:list(data_frames(stream))
            self.assertEqual(c.get(path+"/result",headers=h).status_code,404)
            self.assertTrue(c.get("m5/"+new_id+"/result",headers=h).json()["actions"][0]["cache_hit"])

    def test_04_restart_sse(self):
        with TemporaryDirectory() as tmp:
            with backend(Path(tmp),crash=True) as (c,_):
                thread=c.post("m5/session",json=dict(mode="profiles")).json()["thread_id"]
                h={"X-Thread-ID":thread}
                payload=dict(dataset_ids=["C-1","C-4","C-5","C-6","C-8"],idempotency_key=uuid4().hex)
                task=c.post("m5/jobs",headers=h,json=payload).raise_for_status().json()["task_id"]
                path="jobs/"+task
                with c.stream("GET",path+"/events",headers=h) as r:
                    first=next(data_frames(r))
                cancel=c.post(path+"/cancel",headers=h).raise_for_status().json()
                self.assertEqual(cancel["status"],"cancelled")
                resumed=c.post(path+"/resume",headers=h).raise_for_status().json()
                self.assertNotEqual(resumed["run_id"],cancel["run_id"])
                with c.stream("GET",path+"/events",headers={**h,"Last-Event-ID":str(resumed["revision"])}) as r:
                    cursor=next(data_frames(r))["event_id"]
                cookie=dict(c.cookies)
            with backend(Path(tmp)) as (c,_):
                c.cookies.update(cookie)
                with c.stream("GET",path+"/events",headers={**h,"Last-Event-ID":str(cursor)}) as r:
                    events=list(data_frames(r))
                done=c.get(path,headers=h).raise_for_status().json()
                self.assertEqual(done["status"],"completed")
                self.assertTrue(done["recovered"])
                self.assertEqual([v["event_id"] for v in events],list(range(cursor+1,done["revision"]+1)))
                self.assertEqual(len(c.get("m5/"+task+"/result",headers=h).raise_for_status().json()["files"]),5)
                OBS["recovery"]=dict(cursor=cursor,replayed=len(events),revision=done["revision"],completed=done["counts"]["completed"])
