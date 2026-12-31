"""通过独立临时 SQLite 和回环地址验收生产构建。历史报告只读，每次输出到新目录。"""
from datetime import datetime
import json
import os
from pathlib import Path
from tempfile import TemporaryDirectory
import sqlite3
import subprocess
import sys
import time

from .m2_restart import backend
from src.paths import PROJECT
import psutil

BASE = PROJECT / "reports" / "scada"
M1 = "20261230_005439_036201_M2_1_2/baseline.json"
M22 = "20261230_093226_853787_perf/3-cold.json"


def read(path):
    return json.loads(path.read_text("utf8"))


def save(path,data):
    with path.open("x",encoding="utf8") as f:
        json.dump(data,f,indent=2,ensure_ascii=False,allow_nan=False)


def output():
    folder=BASE/datetime.now().strftime("%Y%m%d_%H%M%S_%f_sse")
    folder.mkdir(parents=True)
    print(folder,flush=True)
    return folder


def sample(pid):
    server=psutil.Process(pid)
    cpu=mb=0
    for p in [server,*server.children(recursive=True)]:
        with p.oneshot():
            use=p.cpu_times()
            cpu+=use.user+use.system
            mb+=p.memory_info().rss/(1024*1024)
    return time.time()*1000,cpu,mb


def match(directory,out,mode):
    baseline={r["uid"]:dict(gap=r["gap"],n=r["comparable"],version=r["v"]) for r in read(BASE/M1)["rows"]}
    previous=read(BASE/M22)["values"]
    assert len(baseline)==73 and baseline==previous
    trials=([read(out/"browser.json")["final"]["task"]] if mode=="functional" else
            [read(x)["task"] for x in sorted(out.glob("*-[1-6].json"))])
    assert len(trials)==(1 if mode=="functional" else 12)
    checked={}
    db=sqlite3.connect(directory/"tasks-v1.sqlite3")
    try:
        for task in trials:
            status,started,finished=db.execute("SELECT status,created,finished FROM jobs WHERE task_id=?",(task,)).fetchone()
            assert status=="completed"
            data=list(db.execute("""SELECT dataset_id,cache_hit,attempt,r.payload FROM job_files f
                                 JOIN analysis_results r USING(result_id) WHERE task_id=?""",(task,)))
            results={}
            for key,hit,attempt,raw in data:
                assert not hit
                val=json.loads(raw)
                results[key]=dict(gap=val["relative_gap"],n=val["counts"]["comparable"],version=val["scope"]["data_version"])
            assert results==baseline==previous
            events=[(seq,action,at*1000,json.loads(payload)["completed"]) for seq,action,at,payload in
                    db.execute("SELECT seq,action,at,payload FROM job_events WHERE task_id=? ORDER BY seq",(task,))]
            assert [e[0] for e in events]==list(range(1,len(events)+1))
            assert sum(e[1]=="completed_file" for e in events)==len(data)
            checked[task]=dict(elapsed_ms=(finished-started)*1000,files=len(results),events=events,
                               hits=sum(row[1] for row in data),same_m1=True,same_m22=True,
                               retried=sum(row[2]>1 for row in data))
        save(out/(mode+"-tasks.json"),checked)
        save(out/(mode+"-values.json"),results)
    finally:
        db.close()


def execute(out,mode):
    functional=mode=="functional"
    with TemporaryDirectory(prefix="sse-") as tmp:
        directory=Path(tmp)
        (directory/"stream-test").touch()
        if functional:
            (directory/"functional").touch()
        samples=[]
        node=None
        log=out/(mode+".log")
        try:
            with log.open("x",encoding="utf8") as stream:
                with backend(directory,crash=functional) as (client,pid):
                    port=client.base_url.port
                    node=subprocess.Popen(["node","frontend/tests/stream.cjs",mode,
                        f"http://127.0.0.1:{port}/",str(out),tmp],cwd=PROJECT,stdout=stream,stderr=subprocess.STDOUT)
                    deadline=time.monotonic()+360
                    while node.poll() is None and time.monotonic()<deadline:
                        if functional and (directory/"crash").exists():
                            (directory/"listen-port").write_text(str(port))
                            break
                        if not functional:
                            samples.append(sample(pid))
                        time.sleep(.05)
                    if not functional:
                        assert node.returncode==0, "性能验收未完成"
                        save(out/"backend-samples.json",samples)
                if functional:
                    assert (directory/"crash").exists(),"浏览器未到达重启点"
                    with backend(directory) as (_,new_pid):
                        assert node.wait(timeout=125)==0
                        save(out/"restart.json",dict(before=pid,after=new_pid,port=port))
            match(directory,out,mode)
        finally:
            (directory/"pause").unlink(missing_ok=True)
            if node and node.poll() is None:
                node.terminate()
                node.wait(timeout=10)
            print(log.read_text("utf8",errors="replace")[-1500:],flush=True)


def regression(out):
    """旧版浏览器验收也连接临时库，避免 -Action Jobs 的写操作进入业务会话。"""
    with TemporaryDirectory(prefix="scada-regression-") as tmp, backend(Path(tmp)) as (client,_):
        env=dict(os.environ,PYTHONUTF8="1",SCADA_URL=f"http://127.0.0.1:{client.base_url.port}/")
        refs={}
        for name in ("acceptance","m2_acceptance"):
            run=subprocess.run([sys.executable,"-B","-m","scada_tests."+name],cwd=PROJECT,
                               env=env,stdout=subprocess.PIPE,stderr=subprocess.STDOUT)
            (out/(name+".log")).write_bytes(run.stdout)
            lines=run.stdout.decode("utf8",errors="replace").splitlines()
            print(lines[0],lines[-1],flush=True)
            run.check_returncode()
            proof=Path(next(line for line in lines if line.startswith("验收目录")).split(maxsplit=1)[1])
            report=read(proof/"acceptance.json")
            refs[name]=dict(folder=proof.name,counts=report["counts"],tests=report["tests"])
        save(out/"regression.json",refs)


def main():
    from .stream_report import report
    out=output()
    with (out/"unit.log").open("x",encoding="utf8") as log:
        subprocess.run([sys.executable,"-B","-m","unittest","-v","scada_tests.test_stream"],
                       stdout=log,stderr=subprocess.STDOUT,check=True,cwd=PROJECT)
    # 已归档基线缺失时提前报错。不能用本轮生成的数据倒填基线。
    for path in (M1,M22):
        if not (BASE/path).is_file():
            raise FileNotFoundError("缺少本地对照存档 "+path)
    execute(out,"functional")
    execute(out,"performance")
    report(out)
    regression(out)


if __name__=="__main__":
    main()
