"""单机任务调度。数据库是有界等待队列，进程池中只放已有计算槽位的文件。"""
from concurrent.futures import ThreadPoolExecutor, wait, FIRST_COMPLETED
from concurrent.futures.process import BrokenProcessPool
import logging
import os
from threading import Event, Thread
from time import time, perf_counter
from ..agent.governance import Controller, Limits, Fault, classify
from ..agent.isolation import Slots

from .jobs import JobStore
from .job_compute import compute_file
import psutil

log = logging.getLogger(__name__)


def limits(catalog):
    # 取最宽的原始 CSV 字节数作保守预算，投影反序列化和时间格对象另留空间。
    # 每个进程仅读一份压缩投影，给交互和系统留两个核及一半可用内存。
    cpus = os.cpu_count() or 1
    free = psutil.virtual_memory().available
    largest = max((p.stat().st_size for p in catalog.data.glob("Wind Farm */datasets/*.csv")
                   if p.is_file()), default=0)
    per_file = max(384 << 20, largest + (128 << 20))
    workers = max(1, min(3, cpus-2, free//(per_file*2)))
    return dict(cpus=cpus, available_bytes=free, largest_file_bytes=largest,
                worker_budget_bytes=per_file, workers=workers)


class Runner:
    def __init__(self, store: JobStore, catalog, workers=None, *, pool_factory=None, compute=compute_file, budget=None):
        self.store, self.catalog = store, catalog
        self.store.projection = getattr(catalog,'cache',None)
        self.capacity = limits(catalog)
        if workers is not None:
            self.capacity["workers"] = max(1, min(workers, self.capacity["workers"]))
        # 线程只监督进程管道。每个文件独占一个可终止槽，不对整池调用 shutdown 来取消单项。
        self.pool_factory = pool_factory or ThreadPoolExecutor
        self.slots = Slots(self.capacity["workers"]) if pool_factory is None else None
        self.budget = budget or Limits(seconds=1800.)
        self.compute = compute
        self.wake, self.stop = Event(), Event()
        self.thread = None
        self.lock = None

    def _own(self):
        # Windows 文件锁随进程退出而释放。禁止另一服务误把仍在计算的文件当作中断任务接管。
        self.lock = self.store.path.with_suffix(".owner").open("a+b")
        try:
            self.lock.seek(0)
            if os.name == "nt":
                import msvcrt
                msvcrt.locking(self.lock.fileno(), msvcrt.LK_NBLCK, 1)
            else:
                import fcntl
                fcntl.flock(self.lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except OSError:
            self.lock.close()
            raise RuntimeError("该工作区已有任务调度器，请勿同时启动多个 Web 后端。") from None

    def start(self):
        self._own()
        self.stop.clear()
        self.resume_pending = self.store.unfinished()
        self.thread = Thread(target=self._run, name="scada-scheduler", daemon=True)
        self.thread.start()

    def close(self):
        self.stop.set()
        self.wake.set()
        if self.thread:
            self.thread.join()
        if self.lock:
            self.lock.close()
        if self.slots:self.slots.close()
        self.store.engine.dispose()

    def _source(self, item):
        d = self.catalog.current_dataset(item["dataset_id"])
        if d is None:
            raise FileNotFoundError
        if d["data_version"] != item["spec"]["data_version"] or self.store.algorithm != item["spec"]["algorithm"]:
            raise ValueError("SOURCE_CHANGED")
        if item["spec"]["mode"] in ("prepare","evaluation"):
            from .backtest import describe_forecast
            if describe_forecast(d,item["spec"],self.store.algorithm)!=item["spec"]:
                raise ValueError("SOURCE_CHANGED")
        if item["spec"]["mode"]=="similarity":
            from .similarity import describe_similarity
            if describe_similarity(d,item["spec"],self.store.algorithm)!=item["spec"]:
                raise ValueError("SOURCE_CHANGED")
        if item["spec"]["mode"] in ("profiles","virtual"):
            from .profiles import describe
            if describe(d,item["spec"],self.store.algorithm)!=item["spec"]:
                raise ValueError("SOURCE_CHANGED")
        if item["spec"]["mode"]=="review":
            from .orchestrator import spec
            if spec(d,item["spec"],self.store.algorithm)!=item["spec"]:
                raise ValueError("SOURCE_CHANGED")
        return d

    def _compute(self,item,d):
        ctrl=item["control"]
        spec=item["spec"]
        row=ctrl.begin(spec["tool"],item["cache_key"])
        compute=self.compute
        if spec["mode"]=="review":
            from .orchestrator import run_review
            compute=run_review
        if spec["mode"] in ("profiles","virtual"):
            from .m5_agent import run_tool
            compute=run_tool
            d={k:d[k] for k in ("dataset_id","farm_id","asset_id","event_id","data_version","raw_version",
                "start","last","step_seconds","off_grid","bad_width","invalid_time","splits","signals","conflicts",
                "encoding","delimiter","status_verified","schema","gaps")}
        if spec["mode"]=="similarity":
            from .curve_agent import run_search
            compute=run_search
            d={k:d[k] for k in ("dataset_id","farm_id","asset_id","event_id","data_version","raw_version",
                "start","last","step_seconds","off_grid","bad_width","invalid_time","splits","signals",
                "status_verified","schema")}
            d["schema"]={k:d["schema"][k] for k in ("power","wind","power_verified","wind_verified","ten_minute_period")}
        if spec["mode"] in ("prepare","evaluation"):
            from .backtest import compute_forecast
            compute=compute_forecast
            # 不向预测进程传递事后档案、事件区间、历史功率统计或其他测点的质量描述。
            d={k:d[k] for k in ("dataset_id","farm_id","asset_id","event_id","data_version","raw_version",
                "start","last","step_seconds","off_grid","bad_width","invalid_time","splits","signals","conflicts",
                "rows","observed","duplicates","missing_rows","status_verified","schema")}
            d["schema"]={k:d["schema"][k] for k in ("power","power_verified","ten_minute_period")}
        row["tool_call_id"]=item["worker_run"]
        try:
            result,ms=ctrl.attempt(row,compute,d,self.catalog.cache,item["spec"],isolated=self.slots is not None)
            if not isinstance(result,dict) or result.get("scope")!=item["spec"] or not isinstance(result.get("counts"),dict):
                raise Fault("invalid_output")
            ctrl.check(row["deadline"])
            if spec["mode"]=="review":
                from ..retrieval.evidence_gate import check_review
                if not check_review(result,spec):raise Fault("invalid_output")
                refs=[v["evidence_ids"][0] for v in result["trace"]]
                row.update(evidence_ids=refs,samples=len(refs))
                ctrl.finish(row,refs,insufficient=not refs)
            elif spec["mode"] in ("profiles","virtual"):
                from ..retrieval.evidence_gate import check_m5
                if not check_m5(result,spec):
                    raise Fault("invalid_output")
                refs=[result["evidence_id"]]
                row.update(evidence_ids=refs,samples=result["counts"]["returned"])
                ctrl.finish(row,refs,insufficient=not row["samples"])
            elif spec["mode"]=="similarity":
                from ..retrieval.evidence_gate import check_windows
                if not check_windows(result,spec):
                    raise Fault("invalid_output")
                refs=[m["evidence_id"] for m in result["matches"]]
                row.update(evidence_ids=refs,samples=len(refs))
                ctrl.finish(row,refs,insufficient=not refs)
            else:
                ctrl.finish(row,[item["cache_key"]],insufficient=(result.get("relative_gap") is None if spec["mode"]=="history" else result["counts"]["trained"]<3))
            return result,ms
        except Exception as exc:
            ctrl.finish(row,error=classify(exc))
            raise
        finally:
            item["execution"]={k:v for k,v in row.items() if k!="worker_pid"}

    def _fail(self, item, exc):
        code = ("MISSING_RAW" if isinstance(exc, FileNotFoundError) else
                "SOURCE_CHANGED" if str(exc) == "SOURCE_CHANGED" else
                "INVALID_RANGE" if isinstance(exc, ValueError) else "FILE_FAILED")
        if isinstance(exc,Fault):
            code={"tool_timeout":"TOOL_TIMEOUT","time_budget":"TIME_BUDGET","cancelled":"CANCELLED",
                  "source_changed":"SOURCE_CHANGED","invalid_arguments":"INVALID_RANGE",
                  "file_not_found":"MISSING_RAW","invalid_output":"INVALID_OUTPUT"}.get(exc.code,"FILE_FAILED")
        self.store.finish(item, ms=max(0, (time()-item["started"])*1000), error=code)

    def _loop(self, pool):
        pending = {}
        while not self.stop.is_set():
            self.wake.clear()
            if pending and self.slots:
                # 取消或新 run_id 会使旧租约消失。每个调度周期只需一次短读取。
                active=self.store.running_tokens()
                for item in pending.values():
                    if item["worker_run"] not in active:item["control"].cancel.set()
            while len(pending) < self.capacity["workers"] and not self.stop.is_set():
                item = self.store.claim()
                if not item:
                    break
                try:
                    item["control"]=Controller(self.budget,slots=self.slots,
                        start=perf_counter()-max(0,time()-item["queued"]))
                    item["control"].check()
                    d = self._source(item)
                    if item["cached"]:
                        ctrl=item["control"]
                        row=ctrl.begin(item["spec"]["tool"],item["cache_key"])
                        row["cache_hit"]=True
                        ctrl.finish(row,[item["cache_key"]])
                        item["execution"]=row
                        self.store.finish(item)
                    else:
                        future = pool.submit(self._compute,item,d)
                        pending[future] = item
                except BrokenProcessPool as exc:
                    self._fail(item, exc)
                    raise
                except Exception as exc:
                    self._fail(item, exc)
            if not pending:
                self.wake.wait(1)
                continue
            done, _ = wait(pending, timeout=.05, return_when=FIRST_COMPLETED)
            for future in done:
                item = pending.pop(future)
                try:
                    result, ms = future.result()
                    self._source(item)
                    self.store.finish(item, result, ms)
                except Exception as exc:
                    self._fail(item, exc)
        # 主动停止时让未提交文件保留 running。下次启动从数据库接管，绝不推断已经成功。
        for future,item in pending.items():
            item["control"].cancel.set()
            future.cancel()

    def _run(self):
        # 工作线程持有一条空闲连接，不持有事务。避免每个文件关闭最后一条连接时
        # 反复创建、检查点同步和删除 WAL。其它连接仍然按请求独立获取。
        with self.store.engine.connect():
            self._dispatch()

    def _dispatch(self):
        while not self.stop.is_set():
            try:
                if self.resume_pending:
                    self.store.recover(self.catalog.scan().data_by_id)
                    self.resume_pending = False
                with self.pool_factory(self.capacity["workers"]) as pool:
                    self._loop(pool)
            except Exception as exc:
                # 异常日志只有类型，不带请求、路径、原始数据或异常正文。
                self.resume_pending = True
                log.warning("SCADA worker restart (%s)", type(exc).__name__)
                self.stop.wait(1)
