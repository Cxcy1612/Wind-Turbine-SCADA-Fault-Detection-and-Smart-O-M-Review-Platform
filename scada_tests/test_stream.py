"""M2.3 测试使用真实目录和计算器，故障与缺失事件只在用例私有数据库制造。"""
import asyncio
import json
from pathlib import Path
from tempfile import TemporaryDirectory
import unittest
from unittest.mock import patch

from src.review_web.app import create_app
from src.review_web.job_stream import JobStream, stream
from src.scada.catalog import Catalog
from src.scada.job_compute import compute_file
from src.scada.events import append_event
from fastapi.testclient import TestClient
from sqlalchemy import event
from .test_jobs import new_thread, sub


def frames(raw):
    return [json.loads(line[5:]) for line in raw.splitlines() if line.startswith("data:")]


class Events(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.cat = Catalog().scan()
        cls.ids = sorted(k for k,v in cls.cat.data_by_id.items() if v["farm_id"] in ("B","C"))

    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.app = create_app(state_dir=Path(tmp.name))
        rt = self.app.state.runtime
        rt.ws.catalog = rt.runner.catalog = self.cat
        self.store = rt.store
        self.addCleanup(self.store.engine.dispose)
        # 不触发生命周期，按测试需要精确控制 claim 和 finish 的时点。
        self.a = TestClient(self.app)
        self.addCleanup(self.a.close)
        self.head = new_thread(self.a)
        self.new()

    def new(self,n=1):
        self.task = sub(self.a,self.head,self.ids[:n])
        self.url = "/api/jobs/"+self.task
        with self.store.tx(False) as c:
            self.owner = tuple(c.exec_driver_sql(
                "SELECT user_id,thread_id FROM jobs WHERE task_id=?",(self.task,)).first())

    def replay(self,after=None):
        headers = dict(self.head)
        if after is not None:
            headers["Last-Event-ID"] = str(after)
        response = self.a.get(self.url+"/events",headers=headers)
        self.assertEqual(response.status_code,200)
        self.assertIn("text/event-stream",response.headers["content-type"])
        self.assertIn("no-store",response.headers["cache-control"])
        self.assertEqual(self.store.events.active,0)
        return frames(response.text)

    def finish(self):
        item = self.store.claim()
        data = self.cat.data_by_id[item["dataset_id"]]
        if item["cached"]:
            return self.store.finish(item)
        return self.store.finish(item,*compute_file(data,self.cat.cache,item["spec"]))

    def change(self,action):
        return self.a.post(self.url+"/"+action,headers=self.head,json={}).raise_for_status().json()

    def test_order_identity_and_replay(self):
        self.finish()
        first = self.replay()
        self.assertEqual([r["event_type"] for r in first],[
            "task_created","task_started","file_started","file_completed","progress","task_completed"])
        fields = set("task_id run_id event_type timestamp file_id completed total failed cached progress elapsed_ms message".split())
        for index,r in enumerate(first,1):
            self.assertTrue(fields <= r.keys())
            self.assertEqual((index,self.task),(r["event_id"],r["task_id"]))
            self.assertNotIn("worker_run",str(r))
        self.assertEqual(first[2]["completed"],0)
        self.assertEqual(first[3]["completed"],1)
        self.assertEqual(first,self.replay(0))
        self.assertEqual(first[3:],self.replay(3))
        self.assertEqual([],self.replay(len(first)))

    def test_invalid_cursor_old_schema_and_missing_sequence(self):
        self.finish()
        for cursor in ["-1","9999","1.0","x","9"*80]:
            snap, = self.replay(cursor)
            self.assertEqual(snap["event_type"],"snapshot")
            self.assertEqual(snap["event_id"],snap["snapshot"]["revision"])
        with self.store.tx() as c:
            c.exec_driver_sql("UPDATE job_events SET payload=NULL WHERE seq=1")
        self.assertEqual(self.replay()[0]["event_type"],"snapshot")
        with self.store.tx() as c:
            c.exec_driver_sql("DELETE FROM job_events WHERE seq=4")
        self.assertEqual(self.replay(1)[0]["event_type"],"snapshot")

    def test_thread_and_cookie_required_before_stream(self):
        self.finish()
        b = TestClient(self.app)
        self.addCleanup(b.close)
        for client,h in [(self.a,{}),(self.a,new_thread(self.a)),(b,new_thread(b)),(b,self.head)]:
            response = client.get(self.url+"/events",headers=h)
            self.assertIn(response.status_code,[404,422])
            self.assertNotIn("text/event-stream",response.headers["content-type"])
            self.assertNotIn(self.task,response.text)
        self.assertEqual(self.store.events.active,0)

    def test_multi_page_partial_retry_failure_and_cache(self):
        self.finish()
        self.new(25)
        self.finish()
        for _ in range(24):
            self.store.finish(self.store.claim(),error="FILE_FAILED")
        items = self.replay()
        self.assertGreater(len(items),64)
        self.assertEqual(list(range(1,len(items)+1)),[r["event_id"] for r in items])
        self.assertEqual(items[3]["event_type"],"file_cached")
        self.assertEqual(items[-1]["event_type"],"task_partial")
        self.assertEqual(items[-1]["failed"],24)
        self.change("retry")
        self.finish()
        self.change("cancel")
        retry = self.replay(len(items))
        self.assertEqual(retry[0]["event_type"],"task_retried")
        self.assertEqual(retry[0]["failed"],0)
        self.new()
        self.store.finish(self.store.claim(),error="FILE_FAILED")
        self.assertEqual(self.replay()[-1]["event_type"],"task_failed")

    def test_cancel_then_resume_rejects_late_writes(self):
        stale = self.store.claim()
        cancelled = self.change("cancel")
        self.assertFalse(self.store.finish(stale,error="FILE_FAILED"))
        self.assertEqual(self.replay()[-1]["event_type"],"task_cancelled")
        self.assertEqual([],self.replay(cancelled["revision"]))
        active = self.change("resume")
        self.assertNotEqual(active["run_id"],stale["run_id"])
        self.assertFalse(self.store.finish(stale,error="FILE_FAILED"))
        self.finish()
        tail=self.replay(cancelled["revision"])
        self.assertEqual(tail[0]["event_type"],"task_resumed")
        self.assertEqual(tail[-1]["event_type"],"task_completed")
        self.assertEqual({x["run_id"] for x in tail},{active["run_id"]})

    def test_rollback_does_not_notify_or_advance(self):
        with patch.object(self.store.events,"notify") as notify:
            with self.assertRaises(RuntimeError):
                with self.store.tx() as db:
                    append_event(db,self.task,"task_started")
                    raise RuntimeError()
            notify.assert_not_called()
        self.assertEqual(self.store.snapshot(self.owner,self.task)["revision"],1)

    def test_replay_to_live_commit_while_client_reads(self):
        async def test():
            it = stream(self.store,self.owner,self.task,0)
            await anext(it)
            self.assertEqual(frames((await anext(it)).decode())[0]["event_id"],1)
            # 第一页已读但异步生成器尚未返回等待点。此时所有后续事务合并为一次唤醒。
            await asyncio.to_thread(self.finish)
            rest = [frames(b.decode())[0]["event_id"] async for b in it]
            self.assertEqual(rest,list(range(2,7)))
        asyncio.run(asyncio.wait_for(test(),5))
        self.assertEqual(self.store.events.active,0)

    def test_disconnect_during_send_unregisters_immediately(self):
        async def test():
            async def fail_after_yield(message):
                if message.get("body",b"").startswith(b"id:"):
                    raise ConnectionResetError
            response = JobStream(stream(self.store,self.owner,self.task,0))
            with self.assertRaises(ConnectionResetError):
                await response.stream_response(fail_after_yield)
            self.assertEqual(self.store.events.active,0)
        asyncio.run(test())

    def test_heartbeat_and_disconnect_no_connection_held(self):
        checked_out = set()
        event.listen(self.store.engine,"checkout",lambda db,*_:checked_out.add(id(db)))
        event.listen(self.store.engine,"checkin",lambda db,*_:checked_out.discard(id(db)))
        async def test():
            it = stream(self.store,self.owner,self.task,1)
            await anext(it)
            line = (await anext(it)).decode()
            self.assertNotIn("id:",line)
            self.assertEqual(frames(line)[0]["event_type"],"heartbeat")
            self.assertEqual(self.store.events.active,1)
            self.assertFalse(checked_out)
            await it.aclose()
        with patch("src.review_web.job_stream.HEARTBEAT_SECONDS",.02):
            asyncio.run(test())
        self.assertEqual(self.store.events.active,0)
        self.assertEqual(self.store.snapshot(self.owner,self.task)["revision"],1)
