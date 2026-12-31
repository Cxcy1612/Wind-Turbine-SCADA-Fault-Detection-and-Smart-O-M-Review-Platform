"""独立计算槽。父进程监督期限，每个槽同一时刻只跑一个受信任的本地函数。"""
from functools import lru_cache
import multiprocessing as mp
import os
from queue import Empty, LifoQueue
from threading import Thread, Lock
import time

from .governance import Fault, classify


def _work(channel):
    # 父进程崩溃时不能遗留占用 CPU 的孤儿进程。子进程没有数据库写权限入口。
    parent=mp.parent_process()
    def watch():
        parent.join()
        os._exit(0)
    Thread(target=watch,daemon=True).start()
    from src import review_web, agent
    while True:
        try:
            message=channel.recv()
        except EOFError:
            return
        if message is None:return
        try:
            fn,args,kwargs=message
            channel.send((True,fn(*args,**kwargs)))
        except Exception as exc:
            channel.send((False,classify(exc)))
        finally:
            del message
            fn=args=kwargs=None


class Slot:
    def __init__(self):
        self.proc=self.channel=None

    def start(self):
        if self.proc and self.proc.is_alive():return
        self.close()
        ctx=mp.get_context("spawn")
        self.channel,remote=ctx.Pipe()
        self.proc=ctx.Process(target=_work,args=(remote,),daemon=True)
        self.proc.start()
        remote.close()

    def close(self):
        if self.channel:
            self.channel.close()
            self.channel=None
        if self.proc:
            if self.proc.is_alive():self.proc.terminate()
            self.proc.join(2)
            if self.proc.is_alive():
                self.proc.kill()
                self.proc.join()
            self.proc.close()
            self.proc=None


_capacity_lock=Lock()


def local_capacity():
    # 并发首次构造时 lru_cache 允许计算两次，需在调用外保护工位上限。
    with _capacity_lock:return _capacity()


@lru_cache(maxsize=1)
def _capacity():
    # 仅限固定内置的本地工具，复用 Python 环境与只读模型权重。执行上下文永远不放在池内。
    import atexit
    pool=Slots(2)
    atexit.register(pool.close)
    return pool


class Slots:
    """只共享进程容量，不保存会话、参数、结果、日志、回调或用户授权。"""
    def __init__(self,size):
        self.all=[Slot() for _ in range(size)]
        self.free=LifoQueue(maxsize=size)
        for slot in self.all:self.free.put(slot)
        self.lock=Lock()
        self.closed=False

    def run(self,fn,args,kwargs,control,row):
        start=time.perf_counter()
        while True:
            control.check(row["deadline"])
            if self.closed:raise Fault("cancelled")
            try:
                slot=self.free.get(timeout=.01)
                break
            except Empty:continue
        row["queue_ms"]+=round((time.perf_counter()-start)*1000,3)
        try:
            with self.lock:
                if self.closed:raise Fault("cancelled")
                slot.start()
            row["worker_pid"]=slot.proc.pid
            try:
                slot.channel.send((fn,args,kwargs))
                while True:
                    control.check(row["deadline"])
                    if self.closed:raise Fault("cancelled")
                    if slot.channel.poll(min(.01,max(0,row["deadline"]-time.perf_counter()))):
                        ok,result=slot.channel.recv()
                        control.check(row["deadline"])
                        break
            except BaseException:
                # 取消等待无法终止真正的 CPU 运算。完成 terminate、join 和管道关闭后才归还配额。
                since=time.perf_counter()
                slot.close()
                row["release_ms"]=round((time.perf_counter()-since)*1000,3)
                raise
            if not ok:raise Fault(result)
            return result
        finally:
            self.free.put(slot)

    def close(self):
        with self.lock:
            if self.closed:return
            self.closed=True
        for _ in self.all:self.free.get().close()

    def __enter__(self):return self
    def __exit__(self,*_):self.close()
