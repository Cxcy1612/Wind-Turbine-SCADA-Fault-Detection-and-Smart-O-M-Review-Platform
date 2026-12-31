"""仅在独立测试进程中启用。允许暂停领取的真实计算，记录数据库借出连接与 HTTP 正文长度。"""
from functools import partial
import time
from threading import Lock


def paused(directory, dataset, cache, spec):
    from src.scada.job_compute import compute_file
    deadline=time.monotonic()+150
    while (directory/"pause").exists():
        if time.monotonic()>deadline:
            raise TimeoutError
        time.sleep(.025)
    return compute_file(dataset,cache,spec)


class Meter:
    def __init__(self,app,metrics):
        self.app,self.metrics=app,metrics

    async def __call__(self,scope,receive,send):
        if scope["type"]!="http" or not scope["path"].startswith("/api/jobs"):
            return await self.app(scope,receive,send)
        s=self.metrics
        s["requests"]+=1
        events=scope["path"].endswith("/events")

        async def read():
            msg=await receive()
            s["upload"]+=len(msg.get("body",b""))
            return msg

        async def write(msg):
            await send(msg)
            if events and msg.get("status")==200:
                s["connections"]+=1
            data=msg.get("body",b"")
            s["download"]+=len(data)
            if events:
                s["pushes"]+=sum(line.startswith(b"id: ") for line in data.splitlines())
        await self.app(scope,read,write)


def instrument(app,directory):
    from sqlalchemy import event
    from starlette.routing import Route
    from starlette.responses import JSONResponse
    rt=app.state.runtime
    if (directory/"functional").exists():
        rt.runner.compute=partial(paused,directory)
    connections=set()
    lock=Lock()
    @event.listens_for(rt.store.engine,"checkout")
    def checkout(db,*_):
        with lock:
            connections.add(id(db))

    @event.listens_for(rt.store.engine,"checkin")
    def checkin(db,*_):
        with lock:
            connections.discard(id(db))

    metrics=dict(requests=0,connections=0,upload=0,download=0,pushes=0)
    if (directory/"functional").exists():
        original=rt.store.finish
        metrics["rejected_late"]=0
        def observed(*args,**kwargs):
            ok=original(*args,**kwargs)
            if not ok:
                metrics["rejected_late"]+=1
            return ok
        rt.store.finish=observed
    app.add_middleware(Meter,metrics=metrics)

    async def probe(request):
        with lock:
            held=len(connections)
        return JSONResponse(dict(**metrics,subscribers=rt.store.events.active,checked_out=held,
                                 workers=rt.runner.capacity["workers"]))
    app.router.routes.insert(0,Route("/__probe",probe))
