"""本机实测。两个独立 Python 进程分别运行 1 槽、多槽，避免前一轮进程池或 SQLite 热结果污染对照。"""
import argparse
from datetime import datetime
import json
import math
from pathlib import Path
import statistics
import subprocess
import sys
from tempfile import TemporaryDirectory
from threading import Event, Thread
import time

from src import review_web
from src.paths import PROJECT
from src.scada.catalog import Catalog
from src.scada.worker import Runner
from src.scada.jobs import JobStore
from src.review_web.jobs_api import Submission
import psutil


def stats(rows):
    def metric(field):
        data = sorted(x[field] for x in rows)
        return dict(mean=statistics.mean(data), p95=data[math.ceil(.95*len(data))-1])
    return {key:metric(key) for key in ("compute_ms","queue_ms","latency_ms")}


def measure(slots, folder):
    cat = Catalog().scan()
    params = Submission(farms=["B","C"], idempotency_key="benchmark").parameters()
    user = "local_benchmark"
    parent = psutil.Process()
    # 与实际部署使用同一磁盘，隔离临时任务表，不复用本机用户的结果。
    with TemporaryDirectory(dir=PROJECT/".scada_cache") as tmp:
        store = JobStore(Path(tmp)/"measure.sqlite3")
        owner = (user, store.session(user)["thread_id"])
        runner = Runner(store, cat, workers=slots)
        runner.start()
        try:
            for key in ["cold", "repeat"]:
                done = Event()
                rss = []
                def sample():
                    while not done.is_set():
                        try:
                            rss.append(sum(proc.memory_info().rss for proc in [parent,*parent.children(recursive=True)]))
                        except psutil.Error:
                            pass
                        done.wait(.05)
                thread = Thread(target=sample, daemon=True)
                thread.start()
                start = time.perf_counter()
                task, _ = store.submit(owner, key, params, cat.data_by_id)
                runner.wake.set()
                while time.perf_counter()-start < 300:
                    result = store.snapshot(owner, task)
                    if result["status"] not in ("running","queued"):
                        break
                    time.sleep(.1)
                wall = time.perf_counter()-start
                done.set()
                thread.join()
                assert result["status"] == "completed", result["counts"]
                rows = result["files"]
                for f in rows:
                    f["latency_ms"] = (f["finished"]-f["queued"])*1000
                values = {i["scope"]["dataset_id"]:dict(gap=i["relative_gap"],n=i["counts"]["comparable"],
                          version=i["scope"]["data_version"]) for i in store.results(owner,task,cat.data_by_id)["items"]}
                assert len(values) == len(rows) and all(v["gap"] is not None for v in values.values())
                summary = dict(files=len(rows), slots=runner.capacity["workers"], elapsed_s=result["elapsed_ms"]/1000,
                               observed_wall_s=wall, files_per_s=len(rows)*1000/result["elapsed_ms"],
                               peak_sampled_rss_mib=max(rss)/2**20, rss_samples=len(rss),
                               cache_hits=result["cache_hits"], **stats(rows))
                print(key, summary, flush=True)
                with (folder/f"{slots}-{key}.json").open("x",encoding="utf8") as fp:
                    json.dump(dict(summary=summary, capacity=runner.capacity, rows=rows, values=values,
                              algorithm=store.algorithm),fp,indent=2)
        finally:
            runner.close()


def run():
    p = argparse.ArgumentParser()
    p.add_argument("--slots", type=int)
    p.add_argument("--folder",type=Path)
    args = p.parse_args()
    if args.slots:
        measure(args.slots, args.folder)
        return
    directory = args.folder or PROJECT/"reports"/"scada"/datetime.now().strftime("%Y%m%d_%H%M%S_%f_perf")
    directory.mkdir(parents=True,exist_ok=False)
    print(directory, flush=True)
    samples = []
    for slots in (1,3):
        subprocess.run([sys.executable,"-B","-m","scada_tests.m2_benchmark","--slots",str(slots),
                        "--folder",str(directory)],cwd=PROJECT,check=True)
        for suffix in ("cold","repeat"):
            samples.append(json.loads((directory/f"{slots}-{suffix}.json").read_text("utf8")))
    assert all(s["values"] == samples[0]["values"] for s in samples)
    print("四组分母、版本与出力差距一致",len(samples[0]["values"]))


if __name__=="__main__":
    run()
