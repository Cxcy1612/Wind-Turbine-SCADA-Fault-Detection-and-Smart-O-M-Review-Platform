"""本地业务库。SQLAlchemy 管理连接，SQLite 短写事务保护状态和对应事件。"""
from contextlib import contextmanager
import json
from time import time
from uuid import uuid4

from .. import review_web  # 接入项目已有的可选 .web_deps
from sqlalchemy import create_engine, event
from sqlalchemy.engine import URL
from sqlalchemy.pool import NullPool

from .service import Problem

# 会话记忆只保留经确认的指代。这里不保存 LangGraph 草稿、原始提问或观测行。
DDL = """
CREATE TABLE IF NOT EXISTS agent_sessions(
 thread_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, last_task TEXT, reference TEXT,
 turn INTEGER NOT NULL DEFAULT 0, updated REAL NOT NULL, UNIQUE(user_id,thread_id));
CREATE TABLE IF NOT EXISTS agent_runs(
 run_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, thread_id TEXT NOT NULL, task_id TEXT NOT NULL,
 status TEXT NOT NULL, timeline TEXT NOT NULL, created REAL NOT NULL,
 FOREIGN KEY(user_id,thread_id) REFERENCES agent_sessions(user_id,thread_id));
CREATE INDEX IF NOT EXISTS agent_active ON agent_runs(status,user_id,created);
CREATE TABLE IF NOT EXISTS jobs(
 task_id TEXT PRIMARY KEY, user_id TEXT NOT NULL, thread_id TEXT NOT NULL,
 request_key TEXT NOT NULL, request_hash TEXT NOT NULL, params TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','partial','cancelled')),
 run_id TEXT NOT NULL, revision INTEGER NOT NULL DEFAULT 0,
 created REAL NOT NULL, started REAL, finished REAL, last_dispatch REAL NOT NULL DEFAULT 0,
 UNIQUE(user_id,thread_id,request_key),
 FOREIGN KEY(user_id,thread_id) REFERENCES agent_sessions(user_id,thread_id));
CREATE TABLE IF NOT EXISTS job_files(
 task_id TEXT NOT NULL REFERENCES jobs, dataset_id TEXT NOT NULL,
 ordinal INTEGER NOT NULL, spec TEXT NOT NULL, cache_key TEXT NOT NULL,
 status TEXT NOT NULL CHECK(status IN ('queued','running','completed','failed','cancelled')),
 attempt INTEGER NOT NULL DEFAULT 0, worker_run TEXT, queued REAL NOT NULL,
 started REAL, finished REAL, queue_ms REAL, compute_ms REAL, error TEXT,
 cache_hit INTEGER NOT NULL DEFAULT 0, result_id TEXT REFERENCES analysis_results,
 PRIMARY KEY(task_id,dataset_id), UNIQUE(task_id,ordinal));
CREATE TABLE IF NOT EXISTS job_events(
 task_id TEXT NOT NULL REFERENCES jobs, seq INTEGER NOT NULL, run_id TEXT NOT NULL,
 action TEXT NOT NULL, dataset_id TEXT, at REAL NOT NULL, reason TEXT, payload TEXT,
 PRIMARY KEY(task_id,seq));
CREATE TABLE IF NOT EXISTS analysis_results(
 result_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES agent_sessions,
 cache_key TEXT NOT NULL, payload TEXT NOT NULL, created REAL NOT NULL,
 UNIQUE(thread_id,cache_key));
CREATE TABLE IF NOT EXISTS tool_runs(
 tool_call_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES agent_sessions,
 task_id TEXT NOT NULL, run_id TEXT NOT NULL, tool TEXT NOT NULL, dataset_id TEXT,
 status TEXT NOT NULL, queue_ms REAL NOT NULL, tool_ms REAL NOT NULL,
 total_ms REAL NOT NULL, cache_hit INTEGER NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS review_sessions(
 thread_id TEXT PRIMARY KEY REFERENCES agent_sessions, version INTEGER NOT NULL DEFAULT 0,
 pref TEXT, memory TEXT, expires REAL);
CREATE TABLE IF NOT EXISTS reports(
 task TEXT PRIMARY KEY REFERENCES jobs, thread TEXT NOT NULL REFERENCES review_sessions,
 run TEXT NOT NULL, seal TEXT NOT NULL, payload TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS applications(
 id TEXT PRIMARY KEY, thread TEXT NOT NULL REFERENCES review_sessions, task TEXT NOT NULL REFERENCES reports,
 request_key TEXT NOT NULL, approval TEXT UNIQUE NOT NULL, version INTEGER NOT NULL,
 seal TEXT NOT NULL, content TEXT NOT NULL, binding TEXT NOT NULL, expires REAL NOT NULL,
 status TEXT NOT NULL, checkpoint TEXT NOT NULL, UNIQUE(thread,request_key));
CREATE TABLE IF NOT EXISTS approvals(
 approval TEXT PRIMARY KEY, application TEXT NOT NULL REFERENCES applications, actor TEXT NOT NULL,
 binding TEXT NOT NULL, version INTEGER NOT NULL, decision TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS review_orders(
 id TEXT PRIMARY KEY, application TEXT NOT NULL UNIQUE REFERENCES applications, approval TEXT NOT NULL UNIQUE REFERENCES approvals,
 status TEXT NOT NULL, version INTEGER NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS review_audit(
 seq INTEGER PRIMARY KEY, application TEXT REFERENCES applications, action TEXT, actor TEXT, created REAL,
 version INTEGER, detail TEXT);
CREATE TABLE IF NOT EXISTS m5_sessions(
 thread_id TEXT PRIMARY KEY REFERENCES agent_sessions, mode TEXT NOT NULL CHECK(mode IN ('profiles','virtual')),
 active_task TEXT REFERENCES jobs);
CREATE TABLE IF NOT EXISTS sensor_batches(
 result_id TEXT PRIMARY KEY REFERENCES analysis_results, estimates BLOB NOT NULL, scores BLOB NOT NULL);
CREATE TABLE IF NOT EXISTS similar_sessions(
 thread_id TEXT PRIMARY KEY REFERENCES agent_sessions, active_task TEXT REFERENCES jobs);
CREATE TABLE IF NOT EXISTS similar_followups(
 task_id TEXT PRIMARY KEY REFERENCES jobs, frozen TEXT NOT NULL, payload TEXT NOT NULL);
CREATE TABLE IF NOT EXISTS forecast_context(
 thread_id TEXT PRIMARY KEY REFERENCES agent_sessions, mode TEXT NOT NULL CHECK(mode IN ('blind','evaluation')),
 selection TEXT, revision INTEGER NOT NULL DEFAULT 0);
CREATE TABLE IF NOT EXISTS forecasts(
 forecast_id TEXT PRIMARY KEY, thread_id TEXT NOT NULL REFERENCES forecast_context,
 task_id TEXT NOT NULL REFERENCES jobs, cache_key TEXT NOT NULL, payload TEXT NOT NULL, created REAL NOT NULL,
 UNIQUE(thread_id,cache_key));
CREATE TABLE IF NOT EXISTS forecast_reveals(
 forecast_id TEXT PRIMARY KEY REFERENCES forecasts, payload TEXT NOT NULL, created REAL NOT NULL);
CREATE TABLE IF NOT EXISTS forecast_batches(
 result_id TEXT PRIMARY KEY REFERENCES analysis_results, predictions BLOB NOT NULL, observations BLOB NOT NULL);
CREATE INDEX IF NOT EXISTS files_queue ON job_files(status,task_id,ordinal);
CREATE INDEX IF NOT EXISTS jobs_owner ON jobs(user_id,thread_id,created);
CREATE INDEX IF NOT EXISTS runs_task ON tool_runs(task_id,run_id);
"""


def one(db, sql, args=()):
    return db.exec_driver_sql(sql, args).mappings().first()


def many(db, sql, args=()):
    return db.exec_driver_sql(sql, args).mappings().all()


def missing():
    return Problem("NOT_FOUND", "此会话没有可访问的任务或记录。", 404)


class Database:
    def __init__(self, path):
        from .events import Notifications
        self.events = Notifications()
        self.path = path
        path.parent.mkdir(parents=True, exist_ok=True)
        # 连接不跨线程共享。WAL 允许只读快照与文件级事务并行。
        self.engine = create_engine(URL.create("sqlite", database=str(path)),
                                    poolclass=NullPool, connect_args={"timeout": 10})

        @event.listens_for(self.engine, "connect")
        def configure(conn, _):
            # WAL + NORMAL 保证进程级崩溃恢复；断电时最近一次检查点之后的提交可能丢失。
            conn.execute("PRAGMA synchronous=NORMAL")
            conn.execute("PRAGMA foreign_keys=ON")
            conn.execute("PRAGMA busy_timeout=10000")

        with self.engine.connect() as db:
            db.exec_driver_sql("PRAGMA journal_mode=WAL")
            db.commit()
        with self.tx() as db:
            for stmt in DDL.split(";"):
                if stmt.strip():
                    db.exec_driver_sql(stmt)
            # M2.2 已有事件允许保留空载荷。首次订阅跨过旧记录时发送一致快照。
            columns = {row[1] for row in db.exec_driver_sql("PRAGMA table_info(job_events)")}
            if "payload" not in columns:
                db.exec_driver_sql("ALTER TABLE job_events ADD COLUMN payload TEXT")
            if "detail" not in {row[1] for row in db.exec_driver_sql("PRAGMA table_info(tool_runs)")}:
                db.exec_driver_sql("ALTER TABLE tool_runs ADD COLUMN detail TEXT")

    @contextmanager
    def tx(self, write=True):
        with self.engine.connect() as db:
            # 状态检查、版本递增、子任务结果及事件必须同时提交或同时撤销。
            db.exec_driver_sql("BEGIN IMMEDIATE" if write else "BEGIN")
            try:
                yield db
                db.commit()
                for task in db.info.pop("event_tasks", ()):
                    self.events.notify(task)
            except BaseException:
                db.rollback()
                raise

    def session(self, user, thread=None, *, create=False):
        if not thread:
            thread = "t_" + uuid4().hex
            create = True
        with self.tx(create) as db:
            if create:
                db.exec_driver_sql("INSERT OR IGNORE INTO agent_sessions(thread_id,user_id,updated) VALUES(?,?,?)",
                                   (thread, user, time()))
            row = one(db, """SELECT s.*,CASE WHEN y.thread_id IS NOT NULL THEN 'review' WHEN x.thread_id IS NOT NULL THEN x.mode WHEN m.thread_id IS NOT NULL THEN 'similarity' ELSE f.mode END AS forecast_mode FROM agent_sessions s
                      LEFT JOIN forecast_context f USING(thread_id) LEFT JOIN similar_sessions m USING(thread_id) LEFT JOIN review_sessions y USING(thread_id) LEFT JOIN m5_sessions x USING(thread_id) WHERE s.thread_id=? AND s.user_id=?""", (thread, user))
            if not row:
                raise missing()
            return dict(row)

    def remember(self, thread, result, reference=None):
        with self.tx() as db:
            self.save_turn(db,thread,result,reference)

    def save_turn(self,db,thread,result,reference=None):
        trace=result["trace"]
        db.exec_driver_sql("""UPDATE agent_sessions SET last_task=?,reference=?,turn=turn+1,
                              updated=? WHERE thread_id=?""", (result["task_id"], reference, time(), thread))
        for a in trace["actions"]:
            db.exec_driver_sql("INSERT OR REPLACE INTO tool_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (a["tool_call_id"], thread, trace["task_id"], trace["run_id"], a["tool"],
                 result["scope"]["dataset_id"], a["status"], a.get("queue_ms",trace["queue_ms"]), a["latency_ms"],
                 a.get("total_ms",trace["total_ms"]), int(a["cache_hit"]), time(), json.dumps(a,ensure_ascii=False)))
