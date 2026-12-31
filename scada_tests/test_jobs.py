"""M2.1 / M2.2。业务库全部在临时目录，暂停、出错及版本变更只发生在隔离环境。"""
from concurrent.futures import ThreadPoolExecutor
from dataclasses import replace
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
import time
import unittest
from unittest.mock import patch
from uuid import uuid4

from src.review_web.app import create_app
from src.review_web.chat import _workflow
from src.review_web.jobs_api import Submission
from src.scada.catalog import Catalog
from src.scada.job_compute import compute_file
from src.scada.jobs import JobStore
from src.scada.readers import read_projection
from src.scada.service import Problem
from src.scada.storage import many
from src.scada.worker import Runner
from fastapi.testclient import TestClient
from scada_tests.test_scada import request, raw_file

OBS = {}


def new_thread(client):
    r = client.post("/api/threads")
    assert r.status_code == 200, r.text
    return {"X-Thread-ID": r.json()["thread_id"]}


def sub(client, header, files, key=None):
    r = client.post("/api/jobs", headers=header, json=dict(dataset_ids=files, idempotency_key=key or uuid4().hex))
    assert r.status_code == 202, r.text
    return r.json()["task_id"]


def until(fn, timeout=25):
    deadline = time.monotonic()+timeout
    while time.monotonic()<deadline:
        value=fn()
        if value:
            return value
        time.sleep(.04)
    raise AssertionError("等待状态转换超时")


class Jobs(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat=Catalog().scan()
        cls.data=cls.cat.data_by_id

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.app=create_app(state_dir=self.root)
        self.rt=self.app.state.runtime
        self.rt.ws.catalog=self.rt.runner.catalog=self.cat
        self.store=self.rt.store
        self.a=TestClient(self.app)
        self.b=TestClient(self.app)
        self.addCleanup(self.a.close)
        self.addCleanup(self.b.close)
        self.h1=new_thread(self.a)
        self.h2=new_thread(self.a)
        self.h3=new_thread(self.b)
        self.user="unit-owner"
        self.owner=self.user,self.store.session(self.user)["thread_id"]

    def runner(self, compute, workers=2):
        runner=Runner(self.store,self.cat,workers,pool_factory=ThreadPoolExecutor,compute=compute)
        self.assertGreaterEqual(runner.capacity["workers"],workers)
        self.rt.runner=runner
        runner.start()
        self.addCleanup(runner.close)
        return runner

    def snap(self, task, head=None, client=None):
        r=(client or self.a).get("/api/jobs/"+task,headers=head or self.h1)
        self.assertEqual(r.status_code,200,r.text[:100])
        return r.json()

    def terminal(self, task, head=None, client=None):
        def check():
            row=self.snap(task,head,client)
            return row if row["status"] not in ("running","queued") else None
        return until(check)

    def direct(self, files, **changes):
        params=Submission(idempotency_key="unit-test",dataset_ids=files,**changes).parameters()
        return self.store.submit(self.owner,uuid4().hex,params,self.data)[0]

    def commit(self, item):
        d=self.data[item["dataset_id"]]
        out,ms=compute_file(d,self.cat.cache,item["spec"])
        self.assertTrue(self.store.finish(item,out,ms))

    def test_M2_01_slow_file_and_independent_users(self):
        started,release=Event(),Event()
        def delayed(d,*args):
            if d["dataset_id"]=="C-1":
                started.set()
                if not release.wait(30):
                    raise TimeoutError
            return compute_file(d,*args)
        self.runner(delayed)
        try:
            first=sub(self.a,self.h1,["C-1"])
            self.assertTrue(started.wait(5))
            second=sub(self.a,self.h2,["B-2"])
            third=sub(self.b,self.h3,["C-58"])
            r2=self.terminal(second,self.h2)
            r3=self.terminal(third,self.h3,self.b)
            self.assertEqual((r2["status"],r3["status"]),("completed","completed"))
            self.assertEqual(self.snap(first)["status"],"running")
            self.assertEqual(self.a.get("/api/health").status_code,200)
            self.assertEqual(len({r2["thread_id"],r3["thread_id"],self.h1["X-Thread-ID"]}),3)
            self.assertTrue(all(x["elapsed_ms"]>=x["files"][0]["queue_ms"]>=0 for x in (r2,r3)))
            OBS["parallel"] = dict(blocked="C-1",finished_before_release=["B-2","C-58"],
                queue_ms=[x["files"][0]["queue_ms"] for x in (r2,r3)])
        finally:
            release.set()
        self.assertEqual(self.terminal(first)["status"],"completed")

    def test_M2_01_llm_state_private_and_same_thread_order(self):
        flow=_workflow()
        flow.llm=replace(flow.llm, debug_validation=True, debug_decision=True)
        original=flow.specs["get_event_evidence"]
        started,release=Event(),Event()
        def delay(**args):
            if str(args["event_id"])=="58":
                started.set()
                if not release.wait(30):
                    raise TimeoutError
            return original.handler(**args)
        flow.specs["get_event_evidence"]=replace(original,handler=delay)
        with ThreadPoolExecutor(3) as pool:
            first=pool.submit(flow.run,"为什么需要人工复核？",58,"session-test-A")
            try:
                self.assertTrue(started.wait(10))
                later=pool.submit(flow.run,"查看提前预警",49,"session-test-A")
                other=pool.submit(flow.run,"数据间断能证明停机吗？",36,"session-test-B").result(15)
                self.assertFalse(later.done())
            finally:
                release.set()
            a,b=first.result(15),later.result(15)
        states=[a,other,b]
        self.assertEqual([s["event_id"] for s in states], ["58","36","49"])
        self.assertEqual(len({s["run_id"] for s in states}),3)
        self.assertGreater(b["trace"][-1]["queue_ms"],0)
        for s in states:
            self.assertEqual(s["model_evidence"]["event_id"],s["event_id"])
            self.assertTrue(all(row["run_id"]==s["run_id"] for row in s["trace"]))
            self.assertEqual(s["usage"]["llm_calls"],sum(len(row["llm_calls"]) for row in s["trace"]))
            self.assertTrue(s["validation_debug"])
            self.assertTrue(s["decision_debug"])
        for field in ("validation_debug","decision_debug","usage","stats","model_evidence"):
            self.assertEqual(len({id(s[field]) for s in states}),3)
        self.assertIsNone(flow.dialogue)
        self.assertIsNone(flow.tracker)
        OBS["llm_mock"] = dict(order=[s["event_id"] for s in states],
                                queue_ms=b["trace"][-1]["queue_ms"], isolated=True)

    def test_M2_02_thread_cookie_ownership_and_references(self):
        sid=self.h1["X-Thread-ID"]
        r=self.a.post("/api/scada/analysis",json=request(self.data["C-1"],session_id=sid)).json()
        eid=r["values"]["windows"][0]["evidence_id"]
        req=dict(task_id=r["task_id"],session_id=sid)
        for client,h in [(self.b,self.h1),(self.a,self.h2),(self.b,self.h3)]:
            other={**req,"session_id":h["X-Thread-ID"]}
            for path in ("export/json","export/csv","chat"):
                body=dict(other,query="为什么标出来？") if path=="chat" else other
                self.assertEqual(client.post("/api/scada/"+path,json=body).status_code,404)
        answer=self.a.post("/api/scada/chat",json=dict(req,query="为什么把这段标出来？",evidence_id=eid)).json()
        follow=self.a.post("/api/scada/chat",json=dict(req,query="刚才这段为什么标出来？")).json()
        self.assertIn(eid,answer["citations"])
        self.assertIn(eid,follow["citations"])
        interval=self.a.post("/api/scada/analysis",json=request(self.data["C-1"],session_id=sid,
                            start=r["values"]["windows"][0]["start"],end=r["values"]["windows"][0]["end"])).json()
        swapped=dict(req,task_id=interval["task_id"],query="刚才这段为什么标出来？")
        self.assertNotIn(eid,self.a.post("/api/scada/chat",json=swapped).json()["citations"])
        self.assertEqual(self.a.post("/api/scada/chat",json=dict(swapped,evidence_id=eid)).status_code,422)
        with self.store.tx(False) as db:
            records=many(db,"SELECT * FROM tool_runs WHERE thread_id=?",(sid,))
            self.assertTrue(records)
            self.assertNotIn("标出来",str(records))
        OBS["ownership"]=dict(rejected=9,correct_reference=True,wrong_interval_rejected=True)

    def test_M2_02_job_owner_idempotency_and_version(self):
        key=uuid4().hex
        with ThreadPoolExecutor(4) as pool:
            ids=list(pool.map(lambda _:sub(self.a,self.h1,["C-1","B-2"],key),range(4)))
        self.assertEqual(len(set(ids)),1)
        self.assertEqual(sub(self.a,self.h1,["B-2","C-1"],key),ids[0])
        self.assertNotEqual(sub(self.b,self.h3,["C-1","B-2"],key),ids[0])
        self.assertEqual(self.a.post("/api/jobs",headers=self.h1,
                         json={"dataset_ids":["C-36"],"idempotency_key":key}).status_code,409)
        url="/api/jobs/"+ids[0]
        for client,head in [(self.a,self.h2),(self.b,self.h1),(self.b,self.h3)]:
            for suffix in ("","/results","/cancel","/retry","/resume"):
                method=client.post if suffix in ("/retry","/resume","/cancel") else client.get
                self.assertEqual(method(url+suffix,headers=head).status_code,404)
        self.assertEqual(self.a.get("/api/jobs",headers=self.h2).json()["items"],[])
        self.assertEqual(self.b.post("/api/threads",headers=self.h1).status_code,404)
        self.assertEqual(self.a.post(url+"/cancel",headers=self.h1,json={"revision":1234}).status_code,409)
        self.assertEqual(self.snap(ids[0])["status"],"queued")

    def test_partial_failure_and_retry(self):
        seen=set()
        def failing(d,*args):
            if d["dataset_id"]=="C-1" and not seen:
                seen.add("first")
                raise OSError("private text")
            return compute_file(d,*args)
        self.runner(failing)
        task=sub(self.a,self.h1,["C-1","B-2","C-58"])
        row=self.terminal(task)
        self.assertEqual((row["status"], row["counts"]["completed"],row["counts"]["failed"]),("partial",2,1))
        self.assertNotIn("private text",str(row))
        self.assertEqual(self.a.post("/api/jobs/"+task+"/retry",headers=self.h1,
                                    json={"revision":row["revision"]}).status_code,200)
        done=self.terminal(task)
        self.assertEqual(done["status"],"completed")
        self.assertEqual(sorted(f["attempt"] for f in done["files"]),[1,1,2])
        OBS["retry"]=dict(initial=row["counts"],after=done["counts"],attempts=[f["attempt"] for f in done["files"]])

    def test_cancel_resume_late_completion(self):
        first=self.direct(["B-2","C-1","C-36"])
        self.commit(self.store.claim())
        old=self.store.claim()
        self.store.control(self.owner,first,"cancel",None)
        self.assertFalse(self.store.finish(old,error="FILE_FAILED"))
        cancelled=self.store.snapshot(self.owner,first)
        self.assertEqual(cancelled["counts"]["cancelled"],2)
        self.store.control(self.owner,first,"resume",cancelled["revision"],self.data)
        current=self.store.claim()
        self.assertFalse(self.store.finish(old,error="FILE_FAILED"))
        self.commit(current)
        self.commit(self.store.claim())
        end=self.store.snapshot(self.owner,first)
        self.assertEqual(end["counts"]["completed"],3)
        self.assertEqual([f["attempt"] for f in end["files"]],[1,2,1])
        OBS["cancel"]=dict(initial=cancelled["counts"],late_writes=0,final=end["counts"])

    def test_M2_05_recover_transactions_and_expired_claim(self):
        task=self.direct(["B-2","C-1","C-36"])
        self.commit(self.store.claim())
        interrupted=self.store.claim()
        new=JobStore(self.store.path)
        new.recover(self.data)
        self.assertFalse(self.store.finish(interrupted,error="FILE_FAILED"))
        self.commit(new.claim())
        self.commit(new.claim())
        j=new.snapshot(self.owner,task)
        self.assertEqual([x["attempt"] for x in j["files"]],[1,2,1])
        self.assertEqual(j["status"],"completed")
        seq=[x["seq"] for x in reversed(j["events"])]
        self.assertEqual(seq,list(range(1,len(seq)+1)))
        self.assertEqual(len(new.results(self.owner,task,self.data)["items"]),3)
        OBS["recovered"]=dict(attempts=[1,2,1],last_sequence=seq[-1],status=j["status"])

    def test_M2_06_source_file_replaced_in_isolated_copy(self):
        # 不改动原件。用真实字段生成只包含所需列的临时副本，再删掉最后一个观测以改变内容版本。
        root=self.root/"copy"
        for uid in ["C-1","B-2"]:
            d=self.data[uid]
            raw_file(root,d,read_projection(d))
        cat=Catalog(root,root/"local").scan()
        data=cat.data_by_id
        params=Submission(idempotency_key="file-change",dataset_ids=list(data)).parameters()
        task,_=self.store.submit(self.owner,"file-change",params,data)
        for _ in data:
            item=self.store.claim()
            value,ms=compute_file(data[item["dataset_id"]],cat.cache,item["spec"])
            self.store.finish(item,value,ms)
        d=data["C-1"]
        raw_file(root,d,read_projection(d,cat.cache)[:-1])
        current=cat.current_dataset("C-1")
        self.assertNotEqual(current["data_version"],d["data_version"])
        self.assertEqual(self.store.results(self.owner,task,cat.data_by_id)["stale"],
                         [dict(dataset_id="C-1",reason="DATA_CHANGED")])
        self.store.control(self.owner,task,"resume",None,cat.data_by_id)
        item=self.store.claim()
        self.assertEqual(item["dataset_id"],"C-1")
        self.assertIsNone(item["cached"])
        self.assertIsNone(self.store.claim())
        OBS["data_invalidation"]=dict(changed="C-1",reused="B-2")

    def test_M2_06_cache_scope_and_algorithm(self):
        self.direct(["C-1"])
        item=self.store.claim()
        self.commit(item)
        hit=self.direct(["C-1"])
        cached=self.store.claim()
        self.assertIsNotNone(cached["cached"])
        self.store.finish(cached)
        for overrides in [dict(min_samples=41),dict(start=self.data["C-1"]["default_start"],
                                                     end=self.data["C-1"]["last"])]:
            self.direct(["C-1"],**overrides)
            miss=self.store.claim()
            self.assertIsNone(miss["cached"])
            self.assertNotEqual(miss["cache_key"],item["cache_key"])
            self.commit(miss)
        self.store.algorithm+=".isolated"
        self.assertEqual(self.store.results(self.owner,hit,self.data)["stale"][0]["reason"],"ALGORITHM_CHANGED")
        self.direct(["C-1"])
        self.assertIsNone(self.store.claim()["cached"])

    def test_farm_A_and_validation(self):
        self.runner(compute_file)
        for bad in (dict(dataset_ids=["../.env"]),dict(farms=["D"]),dict(farms=["B"],dataset_ids=["B-2"]),
                    dict(dataset_ids=["C-1"],as_of="2030"),dict(dataset_ids=["C-1"],user_id="another"),
                    dict(farms=["A","C"],start="2010-01-01T01:10",end="2010-01-01T01:20")):
            self.assertEqual(self.a.post("/api/jobs",headers=self.h1,
                             json=dict(idempotency_key=uuid4().hex,**bad)).status_code,422)
        task=self.a.post("/api/jobs",headers=self.h1,json=dict(idempotency_key="farm-A-all",farms=["A"])).json()["task_id"]
        result=self.terminal(task)
        payload=self.a.get("/api/jobs/"+task+"/results",headers=self.h1).json()
        self.assertEqual(result["counts"]["completed"],sum(x["farm_id"]=="A" for x in self.data.values()))
        self.assertEqual(payload["comparable_files"],0)
        self.assertTrue(all(x["relative_gap"] is None and "STATUS_UNVERIFIED" in x["reason_codes"] for x in payload["items"]))
        OBS["A"]=dict(n=len(payload["items"]),comparable=payload["comparable_files"])

    def test_bounded_admission_and_rollback(self):
        for _ in range(24):
            self.direct(["B-2"])
        with self.assertRaises(Problem) as full:
            self.direct(["C-1"])
        self.assertEqual(full.exception.status,429)
        self.assertEqual(len(self.store.snapshot(self.owner)),24)
        with self.assertRaises(RuntimeError),patch("src.scada.jobs.bump",side_effect=RuntimeError):
            self.store.claim()
        self.assertEqual(self.store.claim()["attempt"],1)
