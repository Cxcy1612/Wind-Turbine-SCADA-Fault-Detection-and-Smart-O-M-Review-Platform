"""交互问答运行头。批任务仍用 jobs/job_events，问答没有文件子任务，不伪造批任务。
每轮最多 8 次工具，一条有界时间线承担 SSE 断线补发；工具明细复用 tool_runs。
"""
import json
from threading import Lock
from time import time
from uuid import uuid4

from .storage import one, many, missing
from .service import Problem
from ..agent.governance import Fault, classify


class AgentRuns:
    def __init__(self,store):
        self.store=store
        self.events=store.events
        self.signals={}
        self.lock=Lock()

    def read(self,db,owner,run):
        row=one(db,"SELECT * FROM agent_runs WHERE user_id=? AND thread_id=? AND run_id=?",(*owner,run))
        if not row:raise missing()
        return row

    def _append(self,db,row,status,kind,**extra):
        tape=json.loads(row["timeline"])
        event=dict(task_id=row["task_id"],run_id=row["run_id"],event_id=len(tape)+1,
                   timestamp=time(),event_type=kind,status=status,**extra)
        tape.append(event)
        db.exec_driver_sql("UPDATE agent_runs SET status=?,timeline=? WHERE run_id=?",
            (status,json.dumps(tape,ensure_ascii=False,allow_nan=False),row["run_id"]))
        db.info.setdefault("event_tasks",set()).add(row["run_id"])

    def stop_active(self):
        # 只通知这个应用正在运行的问答，未结束记录由重启恢复逻辑标记。
        with self.lock:
            for signal in self.signals.values():
                signal.set()

    def recover(self):
        # 进程死亡后只恢复日志；原选区驻内存，不能静默用新快照替换原证据。
        with self.store.tx() as db:
            for row in many(db,"SELECT * FROM agent_runs WHERE status IN ('queued','running','cancelling')"):
                self._append(db,row,"interrupted","agent_end",reason="interrupted")
                db.exec_driver_sql("""UPDATE tool_runs SET status='interrupted',
                    detail=json_set(detail,'$.status','interrupted','$.stop_reason','interrupted')
                    WHERE run_id=? AND status IN ('running','queued')""",(row["run_id"],))

    def reserve(self,owner,task):
        run=uuid4().hex
        with self.store.tx() as db:
            for old in many(db,"SELECT * FROM agent_runs WHERE status='queued' AND created<?",(time()-120,)):
                self._append(db,old,"expired","agent_end",reason="time_budget")
            if one(db,"""SELECT count(*) n FROM agent_runs WHERE user_id=? AND status IN
                    ('queued','running','cancelling')""",(owner[0],))["n"]>=16:
                raise Problem("QUEUE_FULL","并发问答已满。",429)
            db.exec_driver_sql("INSERT INTO agent_runs VALUES(?,?,?,?,'queued','[]',?)",(run,*owner,task,time()))
            self._append(db,self.read(db,owner,run),"queued","agent_queued")
        return run

    def begin(self,owner,trace):
        run=trace.run_id
        with self.lock,self.store.tx() as db:
            row=self.read(db,owner,run)
            if row["task_id"]!=trace.task_id:raise missing()
            if self.events.closing.is_set() or row["status"]!="queued" or time()-row["created"]>120:
                raise Problem("STATE_CONFLICT","本轮已结束或过期，请重新发起。",409)
            self.signals[run]=trace.control.cancel
            self._append(db,row,"running","agent_started")
        trace.publish=lambda action:self.progress(owner,run,action)

    def progress(self,owner,run,action):
        with self.store.tx() as db:
            row=self.read(db,owner,run)
            if row["status"] not in ("running","cancelling"):raise Fault("cancelled")
            if row["status"]=="cancelling" and action["status"] in ("queued","running"):
                raise Fault("cancelled")
            item=dict(action)
            if row["status"]=="cancelling":item.update(status="cancelled",error_type="cancelled")
            self._append(db,row,row["status"],"agent_tool",action=item)
            db.exec_driver_sql("""INSERT INTO tool_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)
                ON CONFLICT(tool_call_id) DO UPDATE SET status=excluded.status,tool_ms=excluded.tool_ms,
                total_ms=excluded.total_ms,detail=excluded.detail,cache_hit=excluded.cache_hit
                WHERE tool_runs.run_id=excluded.run_id AND tool_runs.thread_id=excluded.thread_id""",
                (item["tool_call_id"],owner[1],row["task_id"],run,item["tool"],None,item["status"],
                 item["queue_ms"],item.get("latency_ms",0),item.get("total_ms",0),int(item["cache_hit"]),
                 item["started_at"],json.dumps(item,ensure_ascii=False)))

    def finish(self,owner,trace,result=None,reference=None,error=None):
        run=trace.run_id
        with self.lock,self.store.tx() as db:
            self.signals.pop(run,None)
            row=self.read(db,owner,run)
            if row["status"] not in ("running","cancelling"):return False
            cancelled=row["status"]=="cancelling" or trace.control.cancel.is_set()
            code="cancelled" if cancelled else (classify(error) if error else trace.control.stop)
            status=("cancelled" if code=="cancelled" else "failed" if error else "partial" if code else "completed")
            if status=="completed":
                self.store.save_turn(db,owner[1],result,reference)
            else:
                db.exec_driver_sql("""UPDATE tool_runs SET status=?,detail=json_set(detail,'$.status',?,'$.stop_reason',?)
                        WHERE run_id=? AND status IN ('queued','running')""",(status,status,code,run))
            self._append(db,row,status,"agent_end",reason=code,remaining=trace.control.remaining())
            return status!="cancelled"

    def cancel(self,owner,run):
        with self.lock,self.store.tx() as db:
            row=self.read(db,owner,run)
            if row["status"]=="queued":
                self._append(db,row,"cancelled","agent_end",reason="cancelled")
            elif row["status"]=="running":
                self._append(db,row,"cancelling","agent_cancelling",reason="cancelled")
                if run in self.signals:self.signals[run].set()
            return {"run_id":run,"status":self.read(db,owner,run)["status"]}

    def authorize(self,owner,run):
        with self.store.tx(False) as db:self.read(db,owner,run)

    def event_page(self,owner,run,cursor):
        with self.store.tx(False) as db:
            row=self.read(db,owner,run)
            tape=json.loads(row["timeline"])
        n=len(tape)
        terminal=row["status"] not in ("queued","running","cancelling")
        if not terminal and row["status"]=="queued" and time()-row["created"]>120:
            with self.store.tx() as db:
                fresh=self.read(db,owner,run)
                if fresh["status"]=="queued":self._append(db,fresh,"expired","agent_end",reason="time_budget")
            return self.event_page(owner,run,cursor)
        if not 0<=cursor<=n:
            return [dict(event_id=n,event_type="snapshot",run_id=run,task_id=row["task_id"],
                         timestamp=time(),status=row["status"],events=tape)],n,terminal
        return tape[cursor:],n,terminal
