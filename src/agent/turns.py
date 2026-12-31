"""共享图只共享编排逻辑。每个会话一个先进先出的队列，每轮一个可释放的上下文。"""
from collections import deque
from contextlib import contextmanager
from contextvars import ContextVar
from threading import Condition, RLock
from time import perf_counter


class Turns:
    def __init__(self, lock=None):
        self.condition = Condition(lock or RLock())
        self.queues = {}

    @contextmanager
    def enter(self, key, control=None):
        started = perf_counter()
        ticket = object()
        with self.condition:
            queue = self.queues.setdefault(key, deque())
            queue.append(ticket)
        try:
            with self.condition:
                while queue[0] is not ticket:
                    if control is not None:control.check()
                    self.condition.wait(.05 if control else None)
            # 全局锁只保护队列。同一键的下一位等待，其他键可在任意工具耗时期间进入。
            yield (perf_counter() - started) * 1000
        finally:
            with self.condition:
                queue.remove(ticket)
                if not queue:
                    del self.queues[key]
                self.condition.notify_all()


# LangGraph 同步节点会复制调用上下文。槽位存于本轮字典，绝不写到共享工作流实例。
current_run = ContextVar("agent_run")


class RunField:
    def __set_name__(self, owner, name):
        self.name = name

    def __get__(self, instance, owner):
        if instance is None:
            return self
        return current_run.get({}).get(self.name)

    def __set__(self, instance, value):
        current_run.get()[self.name] = value
