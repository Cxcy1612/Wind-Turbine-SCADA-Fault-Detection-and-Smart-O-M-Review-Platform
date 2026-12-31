"""M2.4。独立 SQLite、真实本地采样、受控故障。任何阻塞桩都不在产品注册表里。"""
import asyncio
from concurrent.futures import ThreadPoolExecutor
from functools import partial
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Event
from time import perf_counter, sleep
from types import SimpleNamespace
import unittest
from unittest.mock import patch
from uuid import uuid4

from src.review_web.app import create_app
from src.agent.governance import Controller, Fault, Limits, classify, fingerprint
from src.agent.isolation import Slots
from src.agent.planner import task
from src.agent.graph import Workflow
from src.agent.config import AgentConfig
from src.llm.usage_tracker import LLMConfig, UsageTracker, LLMError
from src.scada.catalog import Catalog
from src.scada.agent import ask
from src.scada.job_compute import compute_file
from src.scada.service import Trace, Workspace, Problem
from src.scada.supplement import check_window
from src.scada.worker import Runner
from fastapi.testclient import TestClient
from .test_jobs import new_thread, sub, until, OBS
import psutil


def blocked(path):
    # 记录真正开始运行的进程身份。返回时间设置远大于测试的硬性等待上限。
    Path(path).write_text(str(os.getpid()))
    sleep(60)
    return "late"


def blocked_window(marker,*args):
    return blocked(marker)


def busy_file(path,d,cache,spec):
    if d["dataset_id"]=="C-36" and not Path(path).exists():blocked(path)
    return compute_file(d,cache,spec)


def ping():
    return os.getpid()


def rows_of(stream):
    return [json.loads(x[5:]) for x in stream.text.splitlines() if x.startswith("data:")]


def replay(names,proofs=None,**kw):
    ctrl=Controller(Limits(**kw))
    for i,name in enumerate(names):
        row=ctrl.begin(name,name)
        if name in ctrl.cache:row["cache_hit"]=True
        else:ctrl.cache[name]=ctrl.attempt(row,str,name)
        ctrl.finish(row,[proofs[i] if proofs else name])
        if ctrl.stop:break
    return ctrl,row


class Governance(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat=Catalog().scan()

    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root=Path(tmp.name)
        self.ws=Workspace(self.cat)

    def current(self,event=36,limits=None):
        q=SimpleNamespace(session_id="user-thread",event_id=str(event),farm_id="C")
        r=self.ws.history(q,Trace(q.session_id))
        t=Trace(q.session_id,r["task_id"],limits=limits)
        t.scope=r["scope"]
        return r,t

    def client(self):
        app=create_app(state_dir=self.root)
        rt=app.state.runtime
        rt.ws.catalog=rt.runner.catalog=self.cat
        c=TestClient(app)
        self.addCleanup(c.close)
        return rt,c,new_thread(c)

    def test_M2_03_normalized_parameters_and_context(self):
        scope=dict(farm="C",asset="35",file="C-58",version="data",user="me",thread="here",
                   algorithm="2026",start="2024-01-02T13:00",as_of="2024-01-03T00:00")
        key=fingerprint("read",dict(a=7.0,b=True),scope,dict(limit=5))
        self.assertEqual(key,fingerprint("read",{"b":True,"limit":5.0,"a":7},
                         dict(scope,start="2024-01-02 13:00:00")))
        for k in scope:
            other="2024-02-02T00:00" if k in ("as_of","start") else "other"
            self.assertNotEqual(key,fingerprint("read",dict(a=7,b=True,limit=5),dict(scope,**{k:other})))
        for arg in (dict(a="7",b=True),dict(a=7,b=1)):
            self.assertNotEqual(key,fingerprint("read",arg,scope,dict(limit=5)))
        with self.assertRaises(Fault):fingerprint("read",{"a":float("nan")},scope)

    def test_M2_03_repeated_cache_cost(self):
        ctrl,row=replay("AAAAA")
        self.assertEqual((ctrl.calls,len(ctrl.proofs),row["attempts"],ctrl.stop),(3,1,0,"repeat"))
        with self.assertRaisesRegex(Fault,"repeat"):ctrl.begin("A","A")

    def test_M2_03_alternating(self):
        self.assertEqual(replay("ABABAB")[0].stop,"periodic")

    def test_M2_03_periodic(self):
        self.assertEqual(replay("ABCABC")[0].stop,"periodic")

    def test_M2_03_reworded_query(self):
        ctrl,_=replay("ABCD",["ae.error"]*4)
        self.assertEqual((ctrl.stop,len(ctrl.proofs)),("no_progress",1))

    def test_M2_03_real_graph(self):
        plan=[]
        with patch("src.agent.planner.plan",lambda _:dict(task_plan=list(plan),pending_tasks=list(plan))):
            flow=Workflow(AgentConfig(log_dir=None,retrieval_mode="bm25"),generator=SimpleNamespace(generate=lambda _:""))
        a,b,c=[task(n,dict(event_id=58),"复核") for n in ("get_event_metadata","get_offline_prediction","get_early_warning")]
        series={"repeat":[a]*6,"alternating":[a,b]*4,"periodic":[a,b,c]*2,
                "keywords":[task("search_knowledge_base",dict(query=q,top_k=1,mode="bm25"),"知识")
                            for q in ("重构误差","重构误差的含义","什么是重构误差","重构误差是什么")],
                "sensors":[task("get_sensor_description",dict(sensor=f"sensor_{k}_std"),"信号") for k in (140,141,142)]}
        OBS["governance"]={}
        for label,items in series.items():
            with self.subTest(label=label):
                plan[:]=items
                s=flow.run("Event 58 概览",58)
                seq=[row["new_evidence"] for row in s["tool_history"]]
                OBS["governance"][label]=dict(increments=seq,status=s["stop_reason"],cache=s["stats"]["cache_hits"],
                    executions=s["stats"]["executions"],tools=[x["tool_name"] for x in s["tool_history"]])
                self.assertFalse(s["errors"])
                if label=="sensors":
                    self.assertEqual(seq,[1,1,1])
                    self.assertEqual(s["stop_reason"],"completed")
                else:
                    self.assertEqual(s["stop_reason"],"no_progress")
                    self.assertEqual(seq[-2:],[0,0])
                    if label!="keywords":self.assertGreaterEqual(s["stats"]["cache_hits"],2)
                    else:self.assertEqual([x["chunk_id"] for x in s["knowledge_evidence"]],["ae.error#0001"])

    def test_M2_03_valid_sensor(self):
        r,t=self.current()
        start,end="2016-08-20T23:00","2016-08-21T00:00"
        for signal in ("wind","power"):
            d=check_window(self.ws,r,t,signal,start,end)
            self.assertGreater(d["count"],0)
            self.assertEqual(t.actions[-1]["new_evidence"],d["count"])
        self.assertIsNone(t.control.stop)

    def test_M2_03_extended_window(self):
        r,t=self.current()
        for minute in ("30","00"):
            check_window(self.ws,r,t,"wind","2016-08-20T23:"+minute,"2016-08-21T00:00")
        self.assertGreater(t.actions[1]["new_evidence"],0)
        self.assertEqual(len(t.control.proofs),t.actions[1]["samples"])
        with self.assertRaisesRegex(Fault,"supplement_budget"):
            check_window(self.ws,r,t,"wind","2016-08-20T23:00","2016-08-21T00:00")

    def test_M2_03_no_double_count(self):
        r,t=self.current()
        for s in ("2016-08-20T23:00","2016-08-20T23:00:00"):
            check_window(self.ws,r,t,"power",s,"2016-08-21T00:00")
        self.assertTrue(t.actions[1]["cache_hit"])
        self.assertEqual(t.actions[1]["new_evidence"],0)

    def test_M2_03_gap_36(self):
        r,t=self.current()
        gap=r["sampling"]["gaps"][0]
        self.assertEqual((gap["missing"],r["sampling"]["hours"]),(144,24))
        def once():return check_window(self.ws,r,t,"power",gap["start"],gap["end"])
        self.assertEqual(once()["count"],0)
        with self.assertRaisesRegex(Fault,"repeat"):once()
        self.assertFalse(t.control.cache)
        self.assertEqual(t.actions[-1]["attempts"],0)

    def test_M2_03_farm_A_scope(self):
        r,t=self.current()
        with self.assertRaisesRegex(Fault,"scope_mismatch"):
            check_window(self.ws,r,t,"wind","2016-08-15T00:00","2016-08-15T01:00")
        d=next(x for x in self.cat.data_by_id.values() if x["farm_id"]=="A")
        t.scope=dict(dataset_id=d["dataset_id"])
        with self.assertRaisesRegex(Fault,"unsupported_state"):
            check_window(self.ws,dict(r,scope=t.scope),t,"wind",d["start"],d["end"])

    def test_M2_03_partial_report(self):
        r,t=self.current(limits=Limits(supplements=1))
        reply=ask(self.ws,SimpleNamespace(task_id=t.task_id,query="补检缺口前后功率",session_id="user-thread",evidence_id=None),t)
        self.assertTrue(reply["validated"])
        self.assertIn("不能证明停机",reply["answer"])
        self.assertEqual(reply["partial"]["stop_reason"],"supplement_budget")
        self.assertEqual((t.actions[-1]["status"],t.actions[-1]["attempts"]),("budget",0))
        self.assertEqual(len(reply["checks"]),1)
        self.assertEqual(reply["partial"]["obtained"],reply["citations"])
        self.assertEqual(reply["trace"]["token_source"],"no_model")

    def test_M2_03_archive_58_49(self):
        for n in (58,49):
            r,t=self.current(n)
            text=ask(self.ws,SimpleNamespace(task_id=t.task_id,query="三路独立检测",session_id="user-thread",evidence_id=None),t)["answer"]
            self.assertNotIn("Fusion",text)
            if n==58:
                for word in ("19.38%","8.17","0 段"):self.assertIn(word,text)
            else:
                self.assertFalse(r["cards"]["get_early_warning"]["detected"])
                self.assertIn("不能",text)

    def test_M2_04_budget_including_queue(self):
        c=Controller(Limits(seconds=.1),start=perf_counter()-1)
        with self.assertRaisesRegex(Fault,"time_budget"):c.begin("x","k")
        for k,code in [("tools","tool_budget"),("steps","step_budget")]:
            c=Controller(Limits(**{k:1}))
            c.begin("x","k")
            with self.assertRaisesRegex(Fault,code):c.begin("x","k")

    def test_M2_04_token(self):
        tracker=UsageTracker(LLMConfig(max_total_tokens=1),"run",perf_counter())
        with self.assertRaises(LLMError) as caught:
            tracker.invoke(SimpleNamespace(provider="mock"),{"messages":[]},"plan")
        self.assertEqual(caught.exception.code,"token_budget")
        self.assertEqual(tracker.summary()["api_attempts"],0)
        self.assertEqual(tracker.summary()["token_source"],"mock")

    def test_M2_04_async_finally(self):
        released=Event()
        async def busy():
            try:await asyncio.sleep(60)
            finally:released.set()
        ctrl=Controller()
        with self.assertRaisesRegex(Fault,"tool_timeout"):
            asyncio.run(ctrl.asynchronous(ctrl.begin("slow","x",timeout=.15),busy))
        self.assertTrue(released.is_set())

    def test_M2_04_retry(self):
        ctrl=Controller()
        row=ctrl.begin("archive","x")
        def read():
            if row["attempts"]<2:raise ConnectionError()
            return 12
        self.assertEqual(ctrl.attempt(row,read),12)
        self.assertEqual((ctrl.retries,ctrl.calls,row["attempts"]),(1,2,2))
        ctrl.finish(row,["new"])
        self.assertEqual(len(ctrl.proofs),1)

    def test_M2_04_no_retry(self):
        for exc,code in ((PermissionError(),"tool_not_allowed"),(FileNotFoundError(),"file_not_found"),
                         (ValueError(),"invalid_output"),(Fault("scope_mismatch"),"scope_mismatch")):
            ctrl=Controller()
            row=ctrl.begin("read","x")
            with self.assertRaises(type(exc)):
                ctrl.attempt(row,lambda:(_ for _ in ()).throw(exc))
            self.assertEqual(classify(exc),code)
            self.assertEqual(row["attempts"],1)
            self.assertFalse(ctrl.cache)

    def test_M2_04_retry_deadline(self):
        ctrl=Controller(Limits(backoff=2))
        row=ctrl.begin("read","x",timeout=.1)
        with self.assertRaises(ConnectionError):ctrl.attempt(row,lambda:(_ for _ in ()).throw(ConnectionError()))
        self.assertEqual(row["attempts"],1)

    def test_M2_04_format(self):
        r,t=self.current()
        def inspect_window():return {"bad":True}
        with self.assertRaisesRegex(Fault,"invalid_output"):
            t.call(inspect_window,"local",len,params={"version":"v"},validate=lambda d:"count" in d)
        self.assertFalse(t.control.cache)
        self.assertEqual(t.actions[-1]["new_evidence"],0)
        with self.assertRaisesRegex(Fault,"unknown_tool"):t.call(ping,"local",len)

    def test_M2_04_failures(self):
        ctrl=Controller()
        for name in "abc":
            row=ctrl.begin(name,name)
            with self.assertRaises(ArithmeticError):ctrl.attempt(row,lambda:1/0)
            ctrl.finish(row,error="tool_exception")
        self.assertEqual(ctrl.stop,"consecutive_errors")
        self.assertEqual(ctrl.first_failure,"a")

    def test_M2_04_breaker_probe(self):
        ctrl=Controller(Limits(failures=2,cooldown=.16))
        for name in ("read","other","read"):
            row=ctrl.begin(name,uuid4().hex)
            if name=="read":
                with self.assertRaises(ArithmeticError):ctrl.attempt(row,lambda:1/0)
                ctrl.finish(row,error="tool_exception")
            else:ctrl.finish(row,[ctrl.attempt(row,int,4)])
        row=ctrl.begin("read","v")
        with self.assertRaisesRegex(Fault,"circuit_open"):ctrl.attempt(row,int,1)
        ctrl.finish(row,error="circuit_open")
        self.assertFalse(Controller().breakers)
        sleep(.20)
        row=ctrl.begin("read","v2")
        self.assertEqual(ctrl.attempt(row,int,2),2)
        ctrl.finish(row,["recovered"])
        self.assertFalse(ctrl.breakers)

    def isolated_stop(self,cancel):
        label="cancel_process" if cancel else "timeout_process"
        marker=self.root/label
        with Slots(2) as slots,ThreadPoolExecutor(2) as pool:
            ctrl=Controller(slots=slots)
            row=ctrl.begin("ping","ok")
            ctrl.finish(row,[ctrl.attempt(row,ping,isolated=True)])
            row=ctrl.begin("slow","slow",timeout=20 if cancel else 2)
            future=pool.submit(ctrl.attempt,row,blocked,marker,isolated=True)
            until(lambda:marker.exists() and marker.stat().st_size)
            pid=int(marker.read_text())
            child=psutil.Process(pid)
            peer=Controller(slots=slots)
            other=pool.submit(peer.attempt,peer.begin("ping","p"),ping,isolated=True)
            if cancel:ctrl.cancel.set()
            start=perf_counter() if cancel else row["deadline"]
            with self.assertRaisesRegex(Fault,"cancelled" if cancel else "tool_timeout"):future.result(6)
            delay=(perf_counter()-start)*1000
            self.assertFalse(child.is_running())
            self.assertNotEqual(pid,other.result(12))
            self.assertEqual(slots.free.qsize(),2)
            ctrl.finish(row,error="cancelled" if cancel else "tool_timeout")
            self.assertEqual(len(ctrl.proofs),1)
            # 回收后继续执行一次，验证可用性。
            fresh=Controller(slots=slots)
            self.assertNotEqual(fresh.attempt(fresh.begin("ping","x"),ping,isolated=True),pid)
            OBS[label]=dict(dead_after_stop=True,delay_ms=delay,release_ms=row["release_ms"],free=2,unrelated_completed=True)

    def test_M2_04_cancel_process(self):self.isolated_stop(True)

    def test_M2_04_timeout_process(self):self.isolated_stop(False)

    def test_M2_03_incomplete_not_reused(self):
        rt,c,h=self.client()
        dataset=next(k for k,d in self.cat.data_by_id.items() if d["farm_id"]=="A")
        for _ in range(2):
            uid=sub(c,h,[dataset])
            item=rt.store.claim()
            self.assertIsNone(item["cached"])
            val,ms=compute_file(self.cat.data_by_id[dataset],self.cat.cache,item["spec"])
            self.assertIsNone(val["relative_gap"])
            self.assertTrue(rt.store.finish(item,val,ms))
            self.assertEqual(len(c.get("/api/jobs/"+uid+"/results",headers=h).json()["items"]),1)

    def test_M2_03_dynamic_rank_binding(self):
        from src.agent.executor import execute
        from src.agent.state import initial
        from src.agent.tool_registry import registry
        from src.tools import get_sensor_errors
        cfg=AgentConfig(log_dir=None)
        ranks=get_sensor_errors(event_id="58")["sensor_evidence"]
        a,b=(r["feature"] for r in ranks["top_sensors"][:2])
        s=initial("事件测点排名","58","bounded",cfg)
        s.update(sensor=a,sensor_evidence=ranks,current_task=task("get_sensor_description",dict(sensor=b),"补检"))
        self.assertEqual(execute(s,registry(),cfg)["tool_history"][0]["new_evidence"],1)
        for question in ("只查 "+a,"这个测点的定义"):
            s["user_query"]=question
            self.assertEqual(execute(s,registry(),cfg)["result"]["error"],"scope_mismatch")

    def test_M2_04_timeout_partial(self):
        # 先独立预热故障注入模块。Windows spawn 导入时间不计入本项“已开始执行”检验。
        with Slots(1) as slots:
            warm=Controller(slots=slots)
            pid=warm.attempt(warm.begin("ping","ok"),ping,isolated=True)
            r,t=self.current(limits=Limits(tool_seconds=2))
            t.control.slots=slots
            self.assert_partial_timeout(r,t,pid)

    def assert_partial_timeout(self,r,t,pid):
        marker=self.root/"slow"
        reader=partial(blocked_window,marker)
        reader.__name__="inspect_window"
        with patch("src.scada.supplement.inspect_window",reader):
            reply=ask(self.ws,SimpleNamespace(task_id=t.task_id,query="补检缺口前后功率",
                        session_id="user-thread",evidence_id=None),t)
        self.assertTrue(reply["validated"])
        self.assertEqual(reply["partial"]["stop_reason"],"tool_timeout")
        self.assertIn("144",reply["answer"])
        self.assertNotIn("缺口前状态码",reply["answer"])
        self.assertEqual(t.actions[-1]["status"],"timeout")
        self.assertEqual(pid,int(marker.read_text()))
        self.assertFalse(psutil.pid_exists(pid))

    def test_M2_04_stale_after_selection(self):
        r,t=self.current()
        old=self.cat.data_by_id[r["scope"]["dataset_id"]]
        with patch.object(self.cat,"current_dataset",return_value=dict(old,data_version="changed")):
            with self.assertRaisesRegex(Fault,"source_changed"):
                check_window(self.ws,r,t,"wind","2016-08-20T23:00","2016-08-21T00:00")
        self.assertFalse(t.control.cache)

    def test_M2_04_worker_lease(self):
        marker=self.root/"worker"
        rt,c,h=self.client()
        runner=Runner(rt.store,self.cat,2,compute=partial(busy_file,marker))
        runner.start()
        self.addCleanup(runner.close)
        task_id=sub(c,h,["C-36","C-58"])
        runner.wake.set()
        until(lambda:marker.exists() and marker.stat().st_size)
        proc=psutil.Process(int(marker.read_text()))
        url="/api/jobs/"+task_id
        def detail():return c.get(url,headers=h).json()
        until(lambda:detail()["counts"]["completed"]==1)
        old=detail()["run_id"]
        self.assertEqual(c.post(url+"/cancel",headers=h).json()["status"],"cancelled")
        until(lambda:not proc.is_running(),5)
        self.assertEqual(c.post(url+"/resume",headers=h).status_code,200)
        runner.wake.set()
        until(lambda:detail()["status"]=="completed")
        final=detail()
        self.assertNotEqual(old,final["run_id"])
        self.assertEqual(sorted(x["attempt"] for x in final["files"]),[1,2])
        self.assertEqual(len(c.get(url+"/results",headers=h).json()["items"]),2)
        OBS["lease_recovery"]=dict(dead=True,preserved=1,completed=2)

    def test_M2_04_cancel_late_and_restart(self):
        rt,_,_=self.client()
        user="local-user"
        owner=user,rt.store.session(user)["thread_id"]
        runs=rt.runs
        def begin():
            t=Trace(owner[1],"e"*32,run_id=runs.reserve(owner,"e"*32))
            runs.begin(owner,t)
            return t
        a=begin()
        runs.cancel(owner,a.run_id)
        self.assertTrue(a.control.cancel.is_set())
        self.assertFalse(runs.finish(owner,a,{}))
        b=begin()
        self.assertFalse(runs.finish(owner,a,{}))
        from src.scada.runs import AgentRuns
        after=AgentRuns(rt.store)
        after.recover()
        self.assertFalse(runs.finish(owner,b,{}))
        with self.assertRaises(Problem):after.begin(owner,b)
        self.assertEqual(after.event_page(owner,b.run_id,0)[0][-1]["status"],"interrupted")
        self.assertEqual(rt.store.session(*owner)["turn"],0)

    def test_M2_04_replay_after_server_crash(self):
        """杀掉专用临时后端，核实父子退出及重启后同一 Cookie 的工具流补发。"""
        import httpx
        from .m2_restart import backend
        (self.root/"tools-test").touch()
        hold=self.root/"hold"
        hold.touch()
        with ThreadPoolExecutor(1) as pool:
            with backend(self.root,crash=True) as (c,server):
                thread=c.post("threads").json()["thread_id"]
                headers={"X-Thread-ID":thread}
                archive=dict(session_id=thread,event_id="36",farm_id="C")
                record=c.post("scada/history",json=archive).json()
                payload=dict(session_id=thread,task_id=record["task_id"])
                run=c.post("scada/runs",headers=headers,json=payload).json()["run_id"]
                url="scada/runs/"+run
                question=dict(payload,query="补检缺口前后的风速",run_id=run)
                cookie=dict(c.cookies)
                work=pool.submit(c.post,"scada/chat",json=question)
                marker=self.root/"reader"
                until(lambda:marker.exists() and marker.stat().st_size)
                child=psutil.Process(int(marker.read_text()))
                cursor=c.get(url,headers=headers).json()["revision"]
            with self.assertRaises(httpx.HTTPError):work.result(10)
        self.assertFalse(child.is_running())
        hold.unlink()
        with backend(self.root) as (c,new_pid):
            c.cookies.update(cookie)
            tail=rows_of(c.get(url+"/events",headers={**headers,"Last-Event-ID":str(cursor)}))
            self.assertEqual(tail[-1]["event_id"],cursor+1)
            self.assertEqual(tail[-1]["status"],"interrupted")
            self.assertEqual(c.post("scada/chat",json=question).status_code,409)
            fresh=c.post("scada/history",json=archive).json()
            payload.update(task_id=fresh["task_id"])
            next_run=c.post("scada/runs",headers=headers,json=payload).json()["run_id"]
            self.assertNotEqual(run,next_run)
            reply=c.post("scada/chat",json=dict(payload,query="补检缺口前后的风速",run_id=next_run)).json()
            self.assertTrue(reply["validated"])
            self.assertEqual(len(reply["checks"]),2)
            OBS["agent_restart"]=dict(previous=server,current=new_pid,before=cursor,replayed=len(tail),
                        status=tail[-1]["status"],old_reply_denied=True,fresh_verified=True)
            # 留下一个已订阅、尚未提交问题的排队运行。要求主动结束 SSE，
            # 不能等 120 秒过期，也不能等服务器强制超时切断链路。
            pending=c.post("scada/runs",headers=headers,json=payload).raise_for_status().json()["run_id"]
            with c.stream("GET",f"scada/runs/{pending}/events",headers=headers,timeout=5) as stream:
                lines=stream.raise_for_status().iter_lines()
                first=next(s for s in lines if s.startswith("data:"))
                self.assertEqual(json.loads(first[5:])["event_type"],"agent_queued")
                start=perf_counter()
                (self.root/"stop").touch()
                self.assertFalse(any(s.startswith("data:") for s in lines))
                elapsed=perf_counter()-start
                self.assertLess(elapsed,5)
                OBS["agent_restart"]["sse_close_ms"]=round(elapsed*1000,2)

    def test_M2_04_run_stream_and_ownership(self):
        rt,c,h=self.client()
        payload=dict(session_id=h["X-Thread-ID"],event_id="36",farm_id="C")
        data=c.post("/api/scada/history",json=payload).json()
        task_data=dict(session_id=payload["session_id"],task_id=data["task_id"])
        base="/api/scada/runs"
        res=c.post(base,headers=h,json=task_data)
        self.assertEqual(res.status_code,201,res.text)
        run=res.json()["run_id"]
        url=base+"/"+run
        other=new_thread(c)
        other_user=TestClient(c.app)
        self.addCleanup(other_user.close)
        for x,headers in [(c,other),(other_user,h)]:
            self.assertEqual(x.get(url+"/events",headers=headers).status_code,404)
            self.assertEqual(x.post(url+"/cancel",headers=headers).status_code,404)
        reply=c.post("/api/scada/chat",json=dict(task_data,query="补检缺口前后的功率采样",run_id=run))
        self.assertEqual(reply.status_code,200,reply.text[:170])
        obj=reply.json()
        self.assertTrue(obj["validated"])
        self.assertEqual(len(obj["checks"]),2)
        self.assertIn("不能证明停机",obj["answer"])
        events=rows_of(c.get(url+"/events",headers=h))
        self.assertEqual(events[-1]["event_type"],"agent_end")
        self.assertEqual(c.get(url,headers=h).json()["events"],events)
        self.assertEqual(c.get(url,headers=other).status_code,404)
        self.assertEqual([e["event_id"] for e in events],list(range(1,len(events)+1)))
        self.assertEqual(rows_of(c.get(url+"/events",headers={**h,"Last-Event-ID":"3"})),events[3:])
        self.assertEqual(rows_of(c.get(url+"/events",headers={**h,"Last-Event-ID":"999"}))[0]["events"],events)
        self.assertEqual(c.post("/api/scada/chat",json=dict(task_data,query="再问",run_id=run)).status_code,409)
        self.assertEqual(c.post("/api/scada/chat",json=dict(task_data,query="事件58的数据")).status_code,422)
        with rt.store.tx(False) as db:
            rows=db.exec_driver_sql("SELECT detail FROM tool_runs WHERE run_id=?",(run,)).all()
        self.assertEqual(len(rows),3)
        for row in rows:
            action=json.loads(row[0])
            self.assertTrue(all(k in action for k in ("fingerprint","remaining","tool_call_id","latency_ms","new_evidence")))
            self.assertNotIn("补检缺口前后的功率采样",row[0])
        OBS["tool_sse"]=dict(events=len(events),calls=len(rows),replay=len(events[3:]),denied=4)
