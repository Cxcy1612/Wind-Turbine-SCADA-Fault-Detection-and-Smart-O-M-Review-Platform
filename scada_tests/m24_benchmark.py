"""同样的本地调用序列，冻结旧实现观测后重复运行。无外部服务。"""
from dataclasses import replace
from datetime import datetime
from pathlib import Path
from threading import Event, Thread
from types import SimpleNamespace
from unittest.mock import patch
import hashlib
import json
import time
import os


def slow_metadata(**kw):
    # 仅在隔离的测试图替换注册项。旧执行器等到阻塞结束才检查超时。
    time.sleep(.50)
    from src.tools import get_event_metadata
    return get_event_metadata(**kw)


def bench(folder):
    from src import review_web, agent
    from src.paths import PROJECT
    from src.agent.config import AgentConfig
    from src.agent.graph import Workflow
    from src.agent.planner import task
    from src.scada.agent import ask
    from src.scada.service import Workspace,Trace
    from src.scada.catalog import Catalog
    import psutil
    cat=Catalog().scan()
    ws=Workspace(cat)
    planned=[]
    with patch("src.agent.planner.plan",lambda s:dict(task_plan=list(planned),pending_tasks=list(planned))):
        graph=Workflow(AgentConfig(log_dir=None,retrieval_mode="bm25"),generator=SimpleNamespace(generate=lambda s:""))
    meta="get_event_metadata"
    a=task(meta,dict(event_id=58),"只读")
    b=task("get_offline_prediction",dict(event_id=58),"只读")
    c=task("get_early_warning",dict(event_id=58),"只读")
    def retrieve(q):return task("search_knowledge_base",dict(query=q,mode="bm25",top_k=1),"检索")
    def sensor(x):return task("get_sensor_description",dict(sensor=x),"说明")
    plans=dict(repeat=[a]*6,alternating=[a,b]*4,cycle=[a,b,c]*2,
               keywords=[retrieve(q) for q in ("重构误差","重构误差的含义","什么是重构误差","重构误差是什么")],
               sensors=[sensor(x) for x in ("sensor_140_std","sensor_141_std","sensor_142_std")])
    data=[]
    proc=psutil.Process()
    stop=Event()
    rss=[]
    def sample():
        while not stop.is_set():
            try:rss.append(sum(p.memory_info().rss for p in (proc,*proc.children(recursive=True)))/2**20)
            except psutil.Error:pass
            stop.wait(.04)
    def call(name,jobs):
        t=time.perf_counter()
        planned[:]=jobs
        s=graph.run("Event 58 概览",58)
        ms=(time.perf_counter()-t)*1000
        hist=s["tool_history"]
        data.append(dict(kind="injection" if name=="blocked" else "plan",case=name,ms=ms,
            calls=len(hist),executions=s["stats"]["executions"],cache=s["stats"]["cache_hits"],
            duplicates=s["stats"]["duplicates"],reason=s["stop_reason"],errors=[x["code"] for x in s["errors"]],
            knowledge=[x["chunk_id"] for x in s["knowledge_evidence"]],
            sensor=[r["arguments"].get("sensor") for r in hist if r["summary"].get("fields") and r["arguments"].get("sensor")],
            increment=[x.get("new_evidence") for x in hist],
            recovery=[x.get("release_ms") for x in hist]))
    def history(i):
        t=time.perf_counter()
        r=ws.history(SimpleNamespace(farm_id="C",event_id=str(i),session_id="verify-local"),Trace("verify-local"))
        q=SimpleNamespace(task_id=r["task_id"],session_id="verify-local",query="数据间断能证明停机吗" if i==36 else "三路独立判断",evidence_id=None)
        ans=ask(ws,q,Trace(q.session_id,q.task_id))
        valid=ans["validated"] and all(k in r["evidence_ids"] for k in ans["citations"])
        actions=r["trace"]["actions"]+ans["trace"]["actions"]
        data.append(dict(kind="history",case=str(i),ms=(time.perf_counter()-t)*1000,calls=len(actions),
            executions=sum(not x["cache_hit"] for x in actions),cache=sum(x["cache_hit"] for x in actions),
            valid=valid,cited=len(set(ans["citations"])),expected=1 if i==36 else len(r["evidence_ids"]),
            version=r["scope"]["data_version"],answer=ans["answer"]))
    history(58)
    for name,jobs in plans.items():call(name,jobs)
    data.clear()
    watcher=Thread(target=sample,daemon=True)
    watcher.start()
    try:
        for _ in range(3):
            for i in (36,49,58):history(i)
            for name,jobs in plans.items():call(name,jobs)
            with patch.dict(graph.specs,{meta:replace(graph.specs[meta],handler=slow_metadata,timeout=.15)}):
                call("blocked",[a])
    finally:
        stop.set()
        watcher.join()
    fingerprint={f:hashlib.sha256((PROJECT/f).read_bytes()).hexdigest() for f in
                 ["src/agent/executor.py","src/scada/service.py","src/agent/graph.py","scada_tests/m24_benchmark.py"]}
    result=dict(data=data,peak_mib=max(rss),samples=len(rss),code=fingerprint)
    with (folder/"bench.json").open("x",encoding="utf8") as f:json.dump(result,f,indent=2,ensure_ascii=False)
    print([(r["case"],r["calls"],r.get("reason"),r.get("errors"),round(r["ms"],2)) for r in data[:9]],flush=True)
    return result


if __name__=="__main__":
    from src.paths import PROJECT
    folder=PROJECT/"reports"/"scada"/datetime.now().strftime("%Y%m%d_%H%M%S_%f_governance")
    folder.mkdir()
    print(folder,flush=True)
    bench(folder)
