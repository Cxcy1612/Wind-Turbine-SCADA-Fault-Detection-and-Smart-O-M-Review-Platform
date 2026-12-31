"""真实单文件输入、隔离投影和独立 SQLite。只在临时目录内修改实验副本。"""
import copy
import gzip
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from uuid import uuid4
import numpy as np
from .m2_restart import backend
from src.scada.jobs import JobStore
from src.scada.catalog import Catalog
from src.scada.readers import read_projection,timestamp,digest
from src.scada.forecast import at,plan_for,position
from src.scada.similarity import (grid,retrieve,describe_similarity,search_similar_windows,
                                  get_window_followup,band_dtw)
from src.retrieval.evidence_gate import check_windows

OBS={}


class Similarity(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat=Catalog().scan()
        cls.d=cls.cat.data_by_id["C-1"]
        cls.plan=plan_for(cls.d)
        cls.options=dict(mode="similarity",dataset_ids=["C-1"],farms=[],hours=6,channels="both",
                         t=cls.plan["evaluation_start"])
        cls.spec=describe_similarity(cls.d,cls.options,JobStore.algorithm)
        cls.r,_=search_similar_windows(cls.d,cls.cat.cache,cls.spec)

    def test_01_scope(self):
        cases=[]
        for h in (6,24):
            for channels in ("power","both"):
                spec=describe_similarity(self.d,dict(self.options,hours=h,channels=channels),JobStore.algorithm)
                r,_=search_similar_windows(self.d,self.cat.cache,spec)
                self.assertTrue(check_windows(r,spec))
                self.assertEqual(len(r["matches"]),5)
                occupied=set()
                for m in r["matches"]:
                    self.assertLess(m["follow_end"],r["query"]["start"])
                    window=set(range(m["index"],m["index"]+6*h+6))
                    self.assertFalse(occupied&window)
                    occupied.update(window)
                    self.assertEqual(m["power"]["missing"],0)
                    if channels=="both":
                        self.assertEqual(m["wind"]["missing"],0)
                cases.append(dict(hours=h,channels=channels,**r["counts"]))
        OBS["isolation"]=cases

    def test_01_gate(self):
        self.assertFalse(check_windows(self.r,dict(self.spec,dataset_id="C-36")))
        for update in (dict(index=self.r["query"]["index"]),dict(follow_end=self.r["query"]["start"]),
                       dict(score=-1),dict(evidence_id="W5")):
            r=copy.deepcopy(self.r)
            r["matches"][0].update(update)
            r["frozen"]=digest([r["scope"],r["query"],r["matches"]])
            self.assertFalse(check_windows(r,self.spec))

    def test_01_real_gap(self):
        d=self.cat.data_by_id["C-36"]
        a=grid(d,self.cat.cache)
        missing=np.flatnonzero(~np.isfinite(a[:,0]))
        self.assertGreaterEqual(len(missing),144)
        end=int(missing[-1])+1
        a1,b,_,_,reason=retrieve(a,end,36,1)
        self.assertFalse(a1 or b)
        self.assertIn("缺测",reason)
        OBS["gap"]=dict(file="C-36",missing=len(missing),returned=len(b))

    def test_01_dtw_independent(self):
        a=grid(self.d,self.cat.cache)
        n=36
        x,y=a[0:n,:2],a[84:84+n,:2]
        self.assertTrue(np.isfinite([x,y]).all())
        matrix=np.full((n+1,n+1),np.inf)
        matrix[0,0]=0
        for i in range(1,n+1):
            for j in range(max(1,i-3),min(n,i+3)+1):
                matrix[i,j]=np.mean((x[i-1]-y[j-1])**2)+min(matrix[i-1,j],matrix[i,j-1],matrix[i-1,j-1])
        self.assertAlmostEqual(band_dtw(x,y[None])[0],np.sqrt(matrix[n,n]/n))
        self.assertEqual(band_dtw(x,x[None])[0],0.)

    def test_02_outcome(self):
        original=get_window_followup(self.d,self.cat.cache,self.r)
        base=read_projection(self.d,self.cat.cache)
        for mode in ("follow","future"):
            rows=copy.deepcopy(base)
            changed=0
            for row in rows:
                time=row[0]
                if (time>self.spec["t"] if mode=="future" else any(
                        m["follow_start"]<=time<=m["follow_end"] for m in self.r["matches"])):
                    row[1:4]=["999","423.5","-78.32"]
                    changed+=1
            self.assertGreater(changed,0)
            with TemporaryDirectory() as folder:
                path=Path(folder)
                with gzip.open(path/(self.d["raw_version"]+".gz"),"wt",encoding="utf8") as f:
                    json.dump(rows,f)
                rerun,_=search_similar_windows(self.d,path,self.spec)
                self.assertEqual(rerun["matches"],self.r["matches"])
                self.assertEqual(rerun["initial"],self.r["initial"])
                self.assertEqual(rerun["frozen"],self.r["frozen"])
                follow=get_window_followup(self.d,path,rerun)
                self.assertEqual(follow==original,mode=="future")
                OBS[mode]=dict(modified_rows=changed,frozen=rerun["frozen"],matches=len(rerun["matches"]),
                               same_rank=True,same_follow=follow==original)
        OBS["initial_hash"]=self.r["frozen"]

    def test_03_insufficient(self):
        spec=describe_similarity(self.d,dict(self.options,t=at(self.plan,35)),JobStore.algorithm)
        r,_=search_similar_windows(self.d,self.cat.cache,spec)
        self.assertEqual(r["counts"],dict(candidates=0,returned=0))
        self.assertTrue(r["reason"])
        self.assertFalse(get_window_followup(self.d,self.cat.cache,r))
        OBS["empty"]=dict(reason=r["reason"],**r["counts"])

    def test_04_resume(self):
        # 在子任务领取后释放库并重建调度器，强制恢复相同作用域。
        with TemporaryDirectory() as tmp:
            folder=Path(tmp)
            db=JobStore(folder/"tasks-v1.sqlite3")
            owner=("local-check",db.session("local-check")["thread_id"])
            with db.tx() as con:
                con.exec_driver_sql("INSERT INTO similar_sessions(thread_id) VALUES(?)",(owner[1],))
            task,_=db.submit(owner,uuid4().hex,self.options,self.cat.data_by_id)
            db.control(owner,task,"cancel",None)
            self.assertEqual(db.snapshot(owner,task)["status"],"cancelled")
            db.control(owner,task,"resume",None,self.cat.data_by_id)
            item=db.claim()
            db.engine.dispose()
            with backend(folder):
                import time
                db=JobStore(folder/"tasks-v1.sqlite3")
                for _ in range(160):
                    state=db.snapshot(owner,task)
                    if state["status"] not in ("queued","running"):break
                    time.sleep(.15)
                self.assertEqual(state["status"],"completed",state)
                self.assertNotEqual(item["run_id"],state["run_id"])
                self.assertTrue(state["recovered"])
                OBS["recovery"]=dict(task=task,cancelled=True,resume=item["run_id"],recovered=state["run_id"])
                db.engine.dispose()

    def test_04_http(self):
        with TemporaryDirectory() as tmp,backend(Path(tmp)) as (c,_):
            k="similarity/"
            def session():
                return {"X-Thread-ID":c.post(k+"session",json={}).raise_for_status().json()["thread_id"]}
            h=session()
            alt=session()
            blind={"X-Thread-ID":c.post("forecast/session",json={"mode":"blind"}).json()["thread_id"]}
            def submit(t):
                body=dict(t=t,hours=6,channels="both",dataset_id="C-1",idempotency_key=uuid4().hex)
                task=c.post(k+"jobs",headers=h,json=body).raise_for_status().json()["task_id"]
                self.assertTrue(c.post(k+"jobs",headers=h,json=body).json()["duplicate"])
                stream=c.get(f"jobs/{task}/events",headers=h).raise_for_status()
                self.assertIn("completed",stream.text)
                return k+task+"/"
            url=submit(self.spec["t"])
            r=c.get(url+"result",headers=h).raise_for_status().json()
            self.assertEqual(r["matches"],self.r["matches"])
            ask=dict(frozen=r["frozen"],query="当时接下来一小时发生了什么？")
            self.assertFalse(r["following"])
            self.assertEqual(c.get("forecast/catalog",headers=h).status_code,404)
            self.assertEqual(c.get("scada/datasets",headers=h).status_code,404)
            self.assertEqual(c.post(url+"ask",headers=h,json=dict(ask,frozen="0"*64)).status_code,409)
            for cred in (alt,blind):
                self.assertEqual(c.get(url+"result",headers=cred).status_code,404)
                self.assertEqual(c.post(url+"ask",headers=cred,json=ask).status_code,404)
                self.assertEqual(c.get(url+"points",headers=cred).status_code,404)
            a=c.post(url+"ask",headers=h,json=ask).raise_for_status().json()
            self.assertEqual(len(a["following"]),5)
            self.assertEqual(a,c.post(url+"ask",headers=h,json=ask).json())
            earlier=submit(at(self.plan,35))
            self.assertEqual(c.get(url+"result",headers=h).status_code,404)
            q=c.get(earlier+"result",headers=h).json()
            answer=c.post(earlier+"ask",headers=h,json=dict(ask,frozen=q["frozen"])).json()
            self.assertFalse(answer["following"])
            self.assertIn("0 段",answer["answer"])
            c.cookies.clear()
            self.assertEqual(c.get(earlier+"result",headers=h).status_code,404)
            self.assertEqual(c.get(earlier+"points",headers=h).status_code,404)
            self.assertEqual(c.post(earlier+"ask",headers=h,json=ask).status_code,404)
            OBS["http"]=dict(other_user_denied=3,foreign_threads_denied=6,stale=404,wrong_hash=409,
                             sse=True,repeat_follow=True,empty=answer["answer"])
