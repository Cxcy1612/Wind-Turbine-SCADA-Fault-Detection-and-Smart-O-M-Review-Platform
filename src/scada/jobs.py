"""文件是最小检查点。业务状态不依赖浏览器连接，也不依赖 LangGraph 的临时检查点。"""
import json
from time import time
from uuid import uuid4

from .job_compute import ALGORITHM, describe as history_spec
from .events import append_event as bump, snapshot_message, TERMINAL, FILE_FIELDS, TYPES
from .readers import digest
from .service import Problem
from .storage import Database, many, one, missing


def describe(d, params, algorithm):
    if params.get("mode")=="review":
        from .orchestrator import spec
        return spec(d,params,algorithm)
    if params.get("mode") in ("profiles","virtual"):
        from .profiles import describe as describe_m5
        return describe_m5(d,params,algorithm)
    if params.get("mode")=="similarity":
        from .similarity import describe_similarity
        return describe_similarity(d,params,algorithm)
    if params.get("mode") in ("prepare","evaluation"):
        from .backtest import describe_forecast
        return describe_forecast(d,params,algorithm)
    return history_spec(d,params,algorithm)


def encode(value):
    return json.dumps(value, ensure_ascii=False, sort_keys=True, allow_nan=False, separators=(",", ":"))


def conflict(message="状态已更新，请刷新任务后重试。"):
    return Problem("STATE_CONFLICT", message, 409)


def owned(db, owner, task):
    job = one(db, "SELECT * FROM jobs WHERE user_id=? AND thread_id=? AND task_id=?", (*owner, task))
    if not job:
        raise missing()
    return job


def cache_key(owner, spec):
    return digest([*owner, spec])


def quota(db, size):
    row = one(db, """SELECT COUNT(DISTINCT task_id) AS jobs,COUNT(*) AS files
                     FROM job_files WHERE status IN ('queued','running')""")
    if row["jobs"] >= 24 or row["files"] + size > 512:
        raise Problem("QUEUE_FULL", "本机任务队列已满，请稍后提交。", 429)


def settle(db, task):
    counts = {r["status"]: r["n"] for r in many(db,
        "SELECT status,count(*) AS n FROM job_files WHERE task_id=? GROUP BY status", (task,))}
    if counts.get("queued") or counts.get("running"):
        return
    status = "completed" if not counts.get("failed") else ("partial" if counts.get("completed") else "failed")
    db.exec_driver_sql("UPDATE jobs SET status=?,finished=? WHERE task_id=?", (status, time(), task))
    bump(db, task, status)


def change_reason(previous, spec):
    if previous.get("data_version") != spec["data_version"]:
        return "DATA_CHANGED"
    if previous.get("algorithm") != spec["algorithm"]:
        return "ALGORITHM_CHANGED"
    if previous != spec:
        return "SCOPE_CHANGED"
    return None


class JobStore(Database):
    algorithm = ALGORITHM

    def submit(self, owner, key, params, catalog):
        fingerprint = digest(params)
        with self.tx() as db:
            old = one(db, "SELECT task_id,request_hash FROM jobs WHERE user_id=? AND thread_id=? AND request_key=?",
                      (*owner, key))
            if old:
                if old["request_hash"] != fingerprint:
                    raise conflict("该提交编号已经对应另一组参数。")
                return old["task_id"], True
            ids = params["dataset_ids"] or sorted(k for k, d in catalog.items() if d["farm_id"] in params["farms"])
            if not ids or not set(ids).issubset(catalog):
                raise Problem("MISSING_RAW", "文件不存在或范围内没有可读文件。", 422)
            quota(db, len(ids))
            task, now = uuid4().hex, time()
            db.exec_driver_sql("""INSERT INTO jobs(task_id,user_id,thread_id,request_key,request_hash,params,
                               status,run_id,created) VALUES(?,?,?,?,?,?,'queued',?,?)""",
                               (task, *owner, key, fingerprint, encode(params), uuid4().hex, now))
            rows = []
            for i, uid in enumerate(ids):
                spec = describe(catalog[uid], params, self.algorithm)
                rows.append((task, uid, i, encode(spec), cache_key(owner, spec), now))
            db.exec_driver_sql("""INSERT INTO job_files(task_id,dataset_id,ordinal,spec,cache_key,status,queued)
                                  VALUES(?,?,?,?,?,'queued',?)""", rows)
            if params.get("mode")=="similarity":
                if not db.exec_driver_sql("UPDATE similar_sessions SET active_task=? WHERE thread_id=?",
                                          (task,owner[1])).rowcount:
                    raise missing()
            if params.get("mode") in ("profiles","virtual"):
                if not db.exec_driver_sql("UPDATE m5_sessions SET active_task=? WHERE thread_id=? AND mode=?",
                                          (task,owner[1],params["mode"])).rowcount:
                    raise missing()
            bump(db, task, "submitted")
        return task, False

    def running_tokens(self):
        with self.tx(False) as db:
            return {r["worker_run"] for r in many(db,"SELECT worker_run FROM job_files WHERE status='running'")}

    def claim(self):
        """工作槽空闲才取一份文件。按最近派发时间轮转，避免大批量长期独占。"""
        with self.tx() as db:
            row = one(db, """SELECT f.*,j.user_id,j.thread_id,j.run_id,j.status AS parent_status FROM job_files f JOIN jobs j USING(task_id)
                WHERE j.status IN ('queued','running') AND f.status='queued'
                ORDER BY j.last_dispatch,j.created,f.ordinal LIMIT 1""")
            if not row:
                return None
            item = dict(row)
            task, uid, now, token = item["task_id"], item["dataset_id"], time(), uuid4().hex
            db.exec_driver_sql("""UPDATE jobs SET status='running',started=COALESCE(started,?),last_dispatch=?
                                  WHERE task_id=?""", (now, now, task))
            if item["parent_status"] == "queued":
                bump(db, task, "task_started")
            wait = max(0, (now-item["queued"])*1000)
            db.exec_driver_sql("""UPDATE job_files SET status='running',started=?,queue_ms=?,worker_run=?,
                             attempt=attempt+1 WHERE task_id=? AND dataset_id=?""", (now, wait, token, task, uid))
            spec = json.loads(item["spec"])
            db.exec_driver_sql("INSERT INTO tool_runs VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (token,item["thread_id"],task,item["run_id"],spec["tool"],uid,"running",wait,0,wait,0,now,
                 encode(dict(trace_id=item["run_id"],fingerprint=item["cache_key"],started_at=now,user_ref=digest(item["user_id"])[:16],
                             session_ref=digest(item["thread_id"])[:16]))))
            bump(db, task, "started", uid)
            # 旧记录也要核实。无可比值的诊断可以留档，但不可作为可用分析缓存。
            cached = one(db, """SELECT result_id FROM analysis_results WHERE thread_id=? AND cache_key=?
                     AND json_valid(payload) AND json_extract(payload,'$.scope')=? AND (
                       (json_type(payload,'$.relative_gap') IN ('integer','real') AND json_extract(payload,'$.counts.comparable')>0)
                       OR (json_extract(payload,'$.scope.mode')='similarity' AND json_extract(payload,'$.counts.returned')>0)
                       OR (json_extract(payload,'$.scope.mode')='profiles' AND json_extract(payload,'$.counts.returned')>0)
                       OR (json_extract(payload,'$.scope.mode')='virtual' AND json_extract(payload,'$.counts.returned')>0
                           AND EXISTS (SELECT 1 FROM sensor_batches b WHERE b.result_id=analysis_results.result_id))
                       OR (json_extract(payload,'$.counts.trained')=3 AND
                         (json_extract(payload,'$.scope.mode')='prepare' OR
                          (json_extract(payload,'$.scope.mode')='evaluation' AND EXISTS (
                            SELECT 1 FROM forecast_batches b WHERE b.result_id=analysis_results.result_id))))
                     )
                     """, (item["thread_id"],item["cache_key"],item["spec"]))
            if cached and spec["mode"]=="prepare":
                from .forecast import tape_path, scope_for_spec
                # 只在服务启动时绑定缓存根。丢失投影必须重新建立。
                if not getattr(self,"projection",None) or not tape_path(self.projection,scope_for_spec(spec),spec["plan"]).is_file():
                    cached=None
            item.update(worker_run=token, attempt=item["attempt"]+1, spec=spec, started=now, queue_ms=wait,
                        cached=cached["result_id"] if cached else None)
            return item

    def finish(self, item, result=None, ms=0., error=None):
        """校验运行代次及文件租约。取消、恢复或进程接管后，旧写入连缓存都不能更新。"""
        task, uid = item["task_id"], item["dataset_id"]
        with self.tx() as db:
            valid = one(db, """SELECT 1 FROM job_files f JOIN jobs j USING(task_id)
                      WHERE f.task_id=? AND f.dataset_id=? AND f.worker_run=? AND f.status='running'
                      AND j.status='running' AND j.run_id=?""", (task, uid, item["worker_run"], item["run_id"]))
            if not valid:
                return False
            now = time()
            hit = bool(item["cached"] and not error)
            status = "failed" if error else "completed"
            rid = None
            if not error:
                if not hit:
                    if not result or result.get("scope") != item["spec"]:
                        raise ValueError("INVALID_RESULT")
                    blobs=result.pop("_blobs",None)
                    if item["spec"]["mode"] in ("evaluation","virtual") and not blobs:
                        raise ValueError("INVALID_RESULT")
                    if item["spec"]["mode"]=="review" or (result.get("relative_gap") is None and result.get("counts",{}).get("trained")!=3
                            and not result.get("counts",{}).get("returned")):
                        # 隔离为单次归档键，避免下次分析把不可比文件当成缓存命中。
                        item=dict(item,cache_key=digest([item["cache_key"],item["worker_run"]]))
                        db.exec_driver_sql("UPDATE job_files SET cache_key=? WHERE task_id=? AND dataset_id=?",
                                           (item["cache_key"],task,uid))
                    db.exec_driver_sql("""INSERT INTO analysis_results VALUES(?,?,?,?,?)
                      ON CONFLICT(thread_id,cache_key) DO NOTHING""",
                      (uuid4().hex, item["thread_id"], item["cache_key"], encode(result), now))
                rid = one(db, "SELECT result_id FROM analysis_results WHERE thread_id=? AND cache_key=?",
                          (item["thread_id"], item["cache_key"]))["result_id"]
                if not hit and blobs and item["spec"]["mode"]=="virtual":
                    db.exec_driver_sql("INSERT OR IGNORE INTO sensor_batches VALUES(?,?,?)",(rid,*blobs))
                elif not hit and blobs:
                    db.exec_driver_sql("INSERT OR IGNORE INTO forecast_batches VALUES(?,?,?)",(rid,*blobs))
            db.exec_driver_sql("""UPDATE job_files SET status=?,finished=?,compute_ms=?,error=?,cache_hit=?,
                       result_id=?,worker_run=NULL WHERE task_id=? AND dataset_id=?""",
                       (status, now, ms, error, int(hit), rid, task, uid))
            detail=dict(item.get("execution",{}),trace_id=item["run_id"],session_ref=digest(item["thread_id"])[:16],
                        user_ref=digest(item["user_id"])[:16],task_id=task,run_id=item["run_id"],
                        tool_call_id=item["worker_run"],tool=item["spec"]["tool"],
                        fingerprint=cache_key((item["user_id"],item["thread_id"]),item["spec"]),
                        started_at=item["started"],queue_ms=item["queue_ms"],cache_hit=hit)
            detail.setdefault("retries",0)
            detail.setdefault("new_evidence",int(hit))
            detail.setdefault("status","cached" if hit else status)
            detail.setdefault("stop_reason",error.lower() if error else None)
            if "control" in item:detail["remaining"]=item["control"].remaining()
            if error:detail.update(error_type=error.lower(),first_failure=item["spec"]["tool"])
            db.exec_driver_sql("""UPDATE tool_runs SET status=?,tool_ms=?,total_ms=?,cache_hit=?,detail=?
                                WHERE tool_call_id=? AND run_id=?""",
                (status,ms,max(0,(now-item["queued"])*1000),int(hit),encode(detail),item["worker_run"],item["run_id"]))
            bump(db, task, "cache_hit" if hit else status + "_file", uid, error)
            bump(db, task, "progress", uid)
            settle(db, task)
            return True

    def control(self, owner, task, action, version, catalog=None):
        with self.tx() as db:
            job = owned(db, owner, task)
            if version is not None and job["revision"] != version:
                raise conflict()
            active = job["status"] in ("queued", "running")
            if action == "cancel":
                if job["status"] == "cancelled":
                    return
                if not active:
                    raise conflict()
                now = time()
                db.exec_driver_sql("""UPDATE job_files SET status='cancelled',finished=?,worker_run=NULL
                                      WHERE task_id=? AND status IN ('queued','running')""", (now, task))
                db.exec_driver_sql("UPDATE jobs SET status='cancelled',finished=? WHERE task_id=?", (now, task))
                db.exec_driver_sql("""UPDATE tool_runs SET status='cancelled',total_ms=MAX(0,(?-created)*1000+queue_ms),
                                detail=json_set(detail,'$.stop_reason','cancelled')
                                WHERE task_id=? AND run_id=? AND status='running'""",(now,task,job["run_id"]))
                bump(db, task, "cancelled")
                return
            if active:
                raise conflict()
            if action == "retry" and job["status"] not in ("partial", "failed"):
                raise conflict("没有可重试的失败项。")
            if not self._requeue(db, job, action, catalog):
                raise conflict("没有需要继续的子任务，当前结果仍有效。")

    def _requeue(self, db, job, action, catalog):
        task, params = job["task_id"], json.loads(job["params"])
        owner = (job["user_id"], job["thread_id"])
        updates = []
        for row in many(db, "SELECT * FROM job_files WHERE task_id=? ORDER BY ordinal", (task,)):
            uid = row["dataset_id"]
            previous = json.loads(row["spec"])
            d = catalog.get(uid)
            spec = describe(d, params, self.algorithm) if d else previous
            reason = change_reason(previous, spec) if d else "MISSING_RAW"
            # 重试仅重新领取失败项，恢复及重启另外检查已完成项的依赖是否变化。
            if action == "retry":
                if row["status"] != "failed":
                    continue
            elif not reason and row["status"] not in ("queued", "running", "cancelled"):
                continue
            updates.append((uid, spec, reason))
        if not updates:
            return False
        if action != "recovered":
            quota(db, len(updates))
        db.exec_driver_sql("""UPDATE jobs SET run_id=?,status='queued',finished=NULL,last_dispatch=0
                              WHERE task_id=?""", (uuid4().hex, task))
        db.exec_driver_sql("""UPDATE tool_runs SET status='interrupted',detail=json_set(detail,'$.stop_reason','interrupted')
                              WHERE task_id=? AND run_id=? AND status='running'""",(task,job["run_id"]))
        for uid, spec, reason in updates:
            db.exec_driver_sql("""UPDATE job_files SET status='queued',worker_run=NULL,spec=?,cache_key=?,
                   started=NULL,finished=NULL,queued=?,queue_ms=NULL,compute_ms=NULL,error=NULL,cache_hit=0,
                   result_id=NULL WHERE task_id=? AND dataset_id=?""",
                   (encode(spec), cache_key(owner, spec), time(), task, uid))
            if reason:
                bump(db, task, "invalidated", uid, reason)
        bump(db, task, action)
        return True

    def unfinished(self):
        with self.tx(False) as db:
            return bool(one(db, "SELECT 1 FROM jobs WHERE status IN ('queued','running') LIMIT 1"))

    def recover(self, catalog):
        with self.tx() as db:
            for job in many(db, "SELECT * FROM jobs WHERE status IN ('queued','running')"):
                self._requeue(db, job, "recovered", catalog)

    @staticmethod
    def _snapshot(db, job, detail):
        task = job["task_id"]
        files = [dict(x) for x in many(db, f"SELECT {FILE_FIELDS} FROM job_files WHERE task_id=? ORDER BY ordinal", (task,))]
        counts = {s: sum(f["status"] == s for f in files)
                  for s in ("completed","failed","running","queued","cancelled")}
        result = {k:job[k] for k in ("task_id","thread_id","run_id","status","revision","created","started","finished")}
        result.update(total=len(files), counts=counts, cache_hits=sum(f["cache_hit"] for f in files),
                      progress=(counts["completed"]+counts["failed"])/len(files),
                      elapsed_ms=max(0, ((job["finished"] or time())-job["created"])*1000))
        if detail:
            result["files"] = files
            result["params"] = json.loads(job["params"])
            # 旧事件也可从动作得到日志文案。不要从当下计数反推旧快照。
            result["events"] = [dict(r,message=TYPES.get(r["action"],("",r["action"]))[1])
                                for r in many(db, """SELECT seq,action,dataset_id,at,reason,run_id FROM job_events
                                   WHERE task_id=? ORDER BY seq DESC LIMIT 32""",(task,))]
            result["recovered"] = bool(one(db, """SELECT 1 FROM job_events
                          WHERE task_id=? AND action='recovered' AND run_id=? LIMIT 1""",(task,job["run_id"])))
        return result

    def snapshot(self, owner, task=None):
        with self.tx(False) as db:
            if task:
                return self._snapshot(db, owned(db, owner, task), True)
            return [self._snapshot(db, j, False) for j in many(db, """SELECT * FROM jobs WHERE user_id=?
                  AND thread_id=? ORDER BY created DESC LIMIT 50""", owner)]

    def event_page(self, owner, task, cursor, limit=64):
        """每次只读一页。头游标、终态和事件使用同一数据库快照，返回前释放事务。"""
        with self.tx(False) as db:
            job = owned(db, owner, task)
            head = job["revision"]
            terminal = job["status"] in TERMINAL
            if 0 <= cursor <= head:
                rows = many(db, """SELECT seq,payload FROM job_events WHERE task_id=? AND seq>?
                                   ORDER BY seq LIMIT ?""", (task, cursor, limit))
                continuous = (len(rows)==min(limit,head-cursor) and all(
                    row["seq"]==cursor+n and row["payload"] for n,row in enumerate(rows,1)))
                if continuous:
                    return [json.loads(row["payload"]) for row in rows], head, terminal
            # 超前、格式损坏、历史清理、旧版记录缺少载荷时，都从权威快照重新定位。
            return [snapshot_message(self._snapshot(db,job,True))], head, terminal

    def results(self, owner, task, catalog):
        with self.tx(False) as db:
            job = owned(db, owner, task)
            params = json.loads(job["params"])
            if params.get("mode") in ("prepare","evaluation","similarity","profiles","virtual","review"):
                raise missing()
            rows = many(db, """SELECT f.dataset_id,f.spec,r.payload,r.result_id FROM job_files f
                    JOIN analysis_results r ON f.result_id=r.result_id AND f.cache_key=r.cache_key
                    WHERE f.task_id=? AND r.thread_id=? AND f.status='completed' ORDER BY f.ordinal""",
                    (task, owner[1]))
            items, stale = [], []
            for row in rows:
                uid = row["dataset_id"]
                d = catalog.get(uid)
                reason = change_reason(json.loads(row["spec"]), describe(d, params, self.algorithm)) if d else "MISSING_RAW"
                if reason:
                    stale.append(dict(dataset_id=uid, reason=reason))
                else:
                    items.append(dict(result_id=row["result_id"], **json.loads(row["payload"])))
            return dict(task_id=task, revision=job["revision"], items=items, stale=stale,
                        comparable_files=sum(i["relative_gap"] is not None for i in items))
