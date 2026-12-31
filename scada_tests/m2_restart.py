"""隔离目录上的后端进程重启验收。真实 HTTP、SQLite 与进程池，断开客户端后强制终止临时后端进程。"""
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
import argparse
import json
import os
import sqlite3
import subprocess
import sys
import time
from uuid import uuid4

from src import review_web, agent
from src.paths import PROJECT
import httpx
import psutil


def serve(directory):
    import socket
    from threading import Thread
    from src.review_web.server import local_server
    from src.review_web.app import create_app
    app=create_app(state_dir=directory)
    if (directory/"stream-test").exists():
        from .stream_fixture import instrument
        instrument(app,directory)
    if (directory/"tools-test").exists():
        # 仅允许独立的测试 App 在真实补检进程内放置可释放的闸门。
        from functools import partial
        from src.scada import supplement
        from .govern_fixture import gated
        reader=partial(gated,directory)
        reader.__name__="inspect_window"
        supplement.inspect_window=reader
    server=local_server(app,log_level="error")
    sock=socket.socket()
    port=directory/"listen-port"
    sock.bind(("127.0.0.1",int(port.read_text()) if port.exists() else 0))
    def watch():
        while not server.started:
            time.sleep(.05)
        (directory/"ready").write_text(str(sock.getsockname()[1]))
        while not (directory/"stop").exists():
            time.sleep(.05)
        server.should_exit=True
    Thread(target=watch,daemon=True).start()
    server.run(sockets=[sock])


@contextmanager
def backend(directory, crash=False):
    ready,stop=directory/"ready",directory/"stop"
    ready.unlink(missing_ok=True)
    stop.unlink(missing_ok=True)
    proc=subprocess.Popen([sys.executable,"-B","-m","scada_tests.m2_restart","--serve",str(directory)],
            cwd=PROJECT,creationflags=subprocess.CREATE_NO_WINDOW if os.name=="nt" else 0)
    try:
        deadline=time.monotonic()+90
        while not (ready.exists() and ready.stat().st_size):
            assert proc.poll() is None and time.monotonic()<deadline
            time.sleep(.1)
        with httpx.Client(base_url=f"http://127.0.0.1:{ready.read_text()}/api/",timeout=60,trust_env=False) as c:
            yield c,proc.pid
    finally:
        if crash and proc.poll() is None:
            # 仅停止本测试新建的临时后端。模拟无关机回调的退出，检查进程池不会遗留。
            children=psutil.Process(proc.pid).children()
            proc.terminate()
            proc.wait(timeout=10)
            _, alive=psutil.wait_procs(children,timeout=12)
            for p in alive:
                p.terminate()
            assert children and not alive, "临时后端终止后仍有工作进程"
        else:
            stop.touch()
            try:
                assert proc.wait(timeout=60)==0
            except subprocess.TimeoutExpired:
                proc.terminate()
                proc.wait(timeout=10)
                raise


def data_frames(response):
    response.raise_for_status()
    assert response.headers["content-type"].startswith("text/event-stream")
    for line in response.iter_lines():
        if line.startswith("data:"):
            payload=json.loads(line[5:])
            if payload["event_type"]!="heartbeat":
                yield payload


def verify():
    with TemporaryDirectory() as tmp:
        path=Path(tmp)
        with backend(path,crash=True) as (c,pid):
            info=c.post("threads").raise_for_status().json()
            headers={"X-Thread-ID":info["thread_id"]}
            payload=dict(farms=["B","C"],idempotency_key=uuid4().hex)
            task=c.post("jobs",headers=headers,json=payload).raise_for_status().json()["task_id"]
            url="jobs/"+task
            received=[]
            with c.stream("GET",url+"/events",headers=headers) as stream:
                for item in data_frames(stream):
                    received.append(item)
                    if item["completed"] and item["running"]:
                        break
            cursor=received[-1]["event_id"]
            j=received[-1]
            assert 0<j["completed"]<j["total"]
            cookies=httpx.Cookies(c.cookies)
        # 第一进程已经完全退出。记录提交到数据库的检查点，防止将 HTTP 轮询间隙内完成的文件误计为重跑。
        with sqlite3.connect(path/"tasks-v1.sqlite3") as db:
            before={k:(n,r) for k,n,r in db.execute(
                "SELECT dataset_id,attempt,result_id FROM job_files WHERE task_id=? AND status='completed'",(task,))}
        db.close()
        assert 0<len(before)<j["total"]
        with backend(path) as (c,newpid):
            c.cookies.update(cookies)
            dup=c.post("jobs",headers=headers,json=payload).raise_for_status().json()
            assert dup["task_id"]==task and dup["duplicate"]
            with c.stream("GET",url+"/events",headers={**headers,"Last-Event-ID":str(cursor)}) as stream:
                received.extend(data_frames(stream))
            after=c.get(url,headers=headers).raise_for_status().json()
            assert [item["event_id"] for item in received]==list(range(1,after["revision"]+1))
            changed=[item for item in received if item["event_type"]=="task_recovered"]
            assert len(changed)==1 and changed[0]["run_id"]==after["run_id"]
            assert received[-1]["event_type"]=="task_completed"
            values=c.get(url+"/results",headers=headers).raise_for_status().json()
            assert after["status"]=="completed" and after["counts"]["completed"]==j["total"]
            assert after["run_id"]!=j["run_id"] and len(values["items"])==j["total"]
        with sqlite3.connect(path/"tasks-v1.sqlite3") as db:
            final={k:(n,r) for k,n,r in db.execute(
                "SELECT dataset_id,attempt,result_id FROM job_files WHERE task_id=?",(task,))}
            events=list(db.execute("SELECT seq,action FROM job_events WHERE task_id=? ORDER BY seq",(task,)))
        db.close()
        assert all(final[k]==v for k,v in before.items())
        assert [x[0] for x in events]==list(range(1,after["revision"]+1))
        assert sum(x[1]=="recovered" for x in events)==1
        return dict(first_pid=pid,second_pid=newpid,abrupt_exit=True,workers_released=True,task_id=task,total=j["total"],
                    before_restart=len(before),reused_unchanged=len(before),remaining=j["total"]-len(before),
                    completed=after["counts"]["completed"],failed=after["counts"]["failed"],
                    attempts_over_one=sum(x[0]>1 for x in final.values()),events=len(events),duplicate_same_id=True,
                    sse_before=cursor,sse_replayed_and_live=len(received)-cursor,missing=0,duplicates=0)


if __name__=="__main__":
    parser=argparse.ArgumentParser()
    parser.add_argument("--serve",type=Path)
    parser.add_argument("--output",type=Path)
    args=parser.parse_args()
    if args.serve:
        serve(args.serve)
    else:
        proof=verify()
        if args.output:
            with args.output.open("x",encoding="utf8") as f:
                json.dump(proof,f,indent=2)
        print(proof)
