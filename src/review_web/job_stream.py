"""SSE 仅传递已提交的任务进度。所有 SQLite 读取均在工作线程里完成。"""
import asyncio
from time import time

from starlette.concurrency import run_in_threadpool
from starlette.responses import StreamingResponse

from ..scada.events import frame
from ..scada.jobs import owned

HEARTBEAT_SECONDS = 10


class JobStream(StreamingResponse):
    async def stream_response(self, send):
        # 断开也可能发生在 yield 后发送正文的瞬间，此时生成器没有在 await。
        # 主动关闭可立即退出 subscribe，避免等待垃圾回收才注销监听器。
        try:
            await super().stream_response(send)
        finally:
            await self.body_iterator.aclose()


def parse_cursor(value):
    if value is None:
        return 0
    return int(value) if value.isascii() and value.isdigit() and len(value)<=18 else -1


async def stream(store, owner, task, cursor):
    # 先订阅再回放。每次取页之前清信号，读期间或发送期间的提交都会唤醒下一次取页。
    # 即便通知被合并、跨进程丢失，下一次唤醒也按数据库中的连续序号补齐。
    with store.events.subscribe(task) as signal:
        yield b": connected\n\n"
        while not store.events.closing.is_set():
            signal.clear()
            if store.events.closing.is_set():
                return
            events, head, terminal = await run_in_threadpool(store.event_page, owner, task, cursor)
            for item in events:
                cursor = item["event_id"]
                yield frame(item)
            if cursor < head:
                continue
            if terminal or store.events.closing.is_set():
                return
            try:
                await asyncio.wait_for(signal.wait(), HEARTBEAT_SECONDS)
            except asyncio.TimeoutError:
                yield frame(dict(event_type="heartbeat", task_id=task, timestamp=time(), cursor=cursor, message="连接保活"))


def subscribe(store, owner, task, last_id):
    # 先校验再发送 HTTP 200。此处由 FastAPI 同步端点调度到线程池。
    if hasattr(store,"authorize"):
        store.authorize(owner,task)
    else:
        with store.tx(False) as db:
            owned(db, owner, task)
    return JobStream(stream(store, owner, task, parse_cursor(last_id)),
        media_type="text/event-stream", headers={
            "Cache-Control":"no-cache, no-store, no-transform", "X-Accel-Buffering":"no",
        })
