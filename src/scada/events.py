"""持久事件与订阅通知。内存只传唤醒信号，SQLite 序号是补发和实时读取共用的游标。"""
import asyncio
from collections import defaultdict
from contextlib import contextmanager
import json
from threading import Event, Lock
from time import time

from .storage import many, one

TYPES = {
    "submitted": ("task_created", "任务已创建"),
    "task_started": ("task_started", "任务开始执行"),
    "started": ("file_started", "开始计算"),
    "completed_file": ("file_completed", "计算完成"),
    "cache_hit": ("file_cached", "已复用同版本结果"),
    "failed_file": ("file_failed", "计算失败"),
    "progress": ("progress", "处理进度更新"),
    "cancelled": ("task_cancelled", "任务已取消，保留已完成结果"),
    "resume": ("task_resumed", "已继续任务"),
    "retry": ("task_retried", "已重新排队失败文件"),
    "recovered": ("task_recovered", "后端重启，已从检查点恢复"),
    "invalidated": ("file_invalidated", "依赖变更，文件需要重算"),
    "partial": ("task_partial", "部分文件失败，可单独重试"),
    "completed": ("task_completed", "全部文件处理完成"),
    "failed": ("task_failed", "全部文件处理失败"),
}
TERMINAL = {"cancelled", "partial", "completed", "failed"}
FILE_FIELDS = "dataset_id,status,attempt,queue_ms,compute_ms,cache_hit,error,started,finished,queued"


class Notifications:
    """线程安全地从调度线程通知 ASGI 循环。慢客户端最多积压一个信号，不持有连接或结果列表。"""
    def __init__(self):
        self._lock = Lock()
        self._listeners = defaultdict(set)
        self.closing = Event()

    def shutdown(self):
        # 此对象仅属于当前服务实例，关闭订阅不代表任务已完成，不写业务事件。
        self.closing.set()
        with self._lock:
            tasks = list(self._listeners)
        for task in tasks:
            self.notify(task)

    @contextmanager
    def subscribe(self, task):
        entry = (asyncio.get_running_loop(), asyncio.Event())
        with self._lock:
            self._listeners[task].add(entry)
        try:
            yield entry[1]
        finally:
            with self._lock:
                listeners = self._listeners[task]
                listeners.discard(entry)
                if not listeners:
                    del self._listeners[task]

    @property
    def active(self):
        with self._lock:
            return sum(map(len, self._listeners.values()))

    def notify(self, task):
        with self._lock:
            targets = list(self._listeners.get(task, ()))
        for loop, signal in targets:
            try:
                loop.call_soon_threadsafe(signal.set)
            except RuntimeError:
                # 订阅所在循环已关闭，已提交的业务事务不受影响。
                continue


def append_event(db, task, action, uid=None, reason=None):
    """调用方已在短写事务内。保存这一刻的绝对计数，不能用补发时的最新进度倒填旧事件。"""
    kind, message = TYPES[action]
    db.exec_driver_sql("UPDATE jobs SET revision=revision+1 WHERE task_id=?", (task,))
    job = one(db, "SELECT revision,run_id,created,started,finished,status FROM jobs WHERE task_id=?", (task,))
    counts = dict.fromkeys(("queued","running","completed","failed","cancelled"),0)
    cached = 0
    for row in many(db, """SELECT status,COUNT(*) n,SUM(cache_hit) hits FROM job_files
                        WHERE task_id=? GROUP BY status""", (task,)):
        counts[row["status"]] = row["n"]
        cached += row["hits"]
    total = sum(counts.values())
    now = time()
    data = dict(event_id=job["revision"],task_id=task,run_id=job["run_id"],event_type=kind,
                timestamp=now,file_id=uid,total=total,cached=cached,**counts,
                progress=(counts["completed"]+counts["failed"])/total,
                elapsed_ms=max(0, ((job["finished"] or now)-job["created"])*1000),
                message=message, status=job["status"], started=job["started"], finished=job["finished"])
    if uid and action!="progress":
        data["file"] = dict(one(db, f"SELECT {FILE_FIELDS} FROM job_files WHERE task_id=? AND dataset_id=?",
                                (task,uid)))
    if action in {"resume","retry","recovered","cancelled"}:
        # 这些动作会同时改变多份文件，补发时也必须反映当时的文件状态。
        data["files"] = [dict(r) for r in many(db,
            f"SELECT {FILE_FIELDS} FROM job_files WHERE task_id=? ORDER BY ordinal",(task,))]
    db.exec_driver_sql("""INSERT INTO job_events(task_id,seq,run_id,action,dataset_id,at,reason,payload)
                          VALUES(?,?,?,?,?,?,?,?)""", (task,job["revision"],job["run_id"],action,uid,now,
                          reason,json.dumps(data,ensure_ascii=False,allow_nan=False,separators=(",",":"))))
    db.info.setdefault("event_tasks",set()).add(task)


def snapshot_message(detail):
    return dict(event_id=detail["revision"],task_id=detail["task_id"],run_id=detail["run_id"],
                event_type="snapshot",timestamp=time(),file_id=None,**detail["counts"],
                total=detail["total"],cached=detail["cache_hits"],progress=detail["progress"],
                elapsed_ms=detail["elapsed_ms"],status=detail["status"],message="游标无效，已同步最新快照",
                snapshot=detail)


def frame(event):
    # 心跳不分配业务序号，也不改写浏览器的最后一条业务游标。
    prefix = f"id: {event['event_id']}\n" if "event_id" in event else ""
    wire = json.dumps(event,ensure_ascii=False,allow_nan=False,separators=(",",":"))
    return f"{prefix}event: {event['event_type']}\ndata: {wire}\n\n".encode("utf8")
