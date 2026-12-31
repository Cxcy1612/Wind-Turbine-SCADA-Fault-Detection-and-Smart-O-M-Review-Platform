"""每次运行独享的工具治理。预算包含队列、每次尝试和校验，不保存原始参数。"""
import asyncio
from collections import deque
from contextlib import contextmanager
from dataclasses import replace
from contextvars import ContextVar
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import json
import math
import random
import threading
import time
from uuid import uuid4

active = ContextVar("tool_control", default=None)
entered_at = ContextVar("request_received", default=None)


@dataclass(frozen=True)
class Limits:
    seconds: float = 120.
    tool_seconds: float = 60.
    tools: int = 8
    supplements: int = 2
    steps: int = 56
    retries: int = 1
    window: int = 8
    repeats: int = 3
    stalled: int = 3
    rule_stalled: int = 2  # 兼容原规则图的更早停止条件
    failures: int = 3
    cooldown: float = 10.
    backoff: float = .04
    def __post_init__(self):
        for k in ("tools","supplements","steps","retries","window","repeats","stalled","rule_stalled","failures"):
            n=getattr(self,k)
            if type(n) is not int or n < (0 if k in ("tools","supplements","retries") else 1):
                raise ValueError(k)
        if self.window<self.repeats or any(not math.isfinite(v) or v<=0 for v in
                (self.seconds,self.tool_seconds,self.cooldown,self.backoff)):
            raise ValueError("invalid_limits")


@contextmanager
def turn(config,start,mode=None,cancel=None):
    # 图实例只持有编排。可重用进程容量不携带权限、缓存或进度。
    from .isolation import local_capacity
    lim=replace(config.limits,steps=min(config.limits.steps,config.max_steps),tools=min(config.limits.tools,config.max_tool_calls),
                supplements=min(config.limits.supplements,config.max_supplements),
                seconds=min(config.limits.seconds,mode.max_execution_time) if mode else config.limits.seconds)
    controller=Controller(lim,start=start,cancel=cancel,slots=local_capacity())
    token=active.set(controller)
    try:yield controller
    finally:active.reset(token)


class Fault(Exception):
    def __init__(self,code):
        super().__init__(code)
        self.code=code


REASONS={
    "invalid_arguments":"参数不符合工具定义","unknown_tool":"工具未注册","tool_not_allowed":"没有工具权限",
    "scope_mismatch":"请求超出授权范围","file_not_found":"来源文件缺失","missing_data":"缺少可用 SCADA 样本",
    "unsupported_state":"运行状态无法核实","source_changed":"来源版本变化","invalid_output":"工具输出不合规",
    "temporary_network":"临时网络错误","tool_timeout":"单工具超时","tool_exception":"工具执行失败",
    "cancelled":"用户已取消","time_budget":"总时间用尽","tool_budget":"工具次数用尽",
    "step_budget":"步骤用尽","supplement_budget":"补检次数用尽","token_budget":"模型用量预算用尽",
    "llm_budget":"模型调用用尽","circuit_open":"工具熔断冷却中","repeat":"同一调用没有新增证据",
    "periodic":"重复工具序列没有新增证据","no_progress":"连续没有新增有效证据",
    "consecutive_errors":"连续工具错误","interrupted":"服务重启，运行已中止"}
ALIASES={"missing_raw":"file_not_found","missing_archive":"file_not_found","status_unverified":"unsupported_state",
         "invalid_range":"invalid_arguments","unsupported_grid":"unsupported_state","invalid_reference":"scope_mismatch",
         "task_not_found":"scope_mismatch","timeout":"tool_timeout","file_failed":"tool_exception"}


def classify(exc):
    code=str(getattr(exc,"code","")).lower()
    if isinstance(exc,FileNotFoundError):return "file_not_found"
    if isinstance(exc,PermissionError):return "tool_not_allowed"
    if isinstance(exc,TimeoutError):return "tool_timeout"
    if isinstance(exc,ConnectionError):return "temporary_network"
    if isinstance(exc,ValueError):
        code=str(exc).lower()
        if code not in ALIASES and code not in REASONS:return "invalid_output"
    return ALIASES.get(code,code if code in REASONS else "tool_exception")


def _normalize(x,key=None):
    if isinstance(x,dict):return {k:_normalize(v,k) for k,v in x.items()}
    if isinstance(x,(list,tuple)):return [_normalize(v) for v in x]
    if isinstance(x,float):
        if not math.isfinite(x):raise Fault("invalid_arguments")
        if x.is_integer():return int(x)
    if key in {"start","end","as_of","reference_start","reference_end"} and isinstance(x,str):
        # SCADA 是匿名本地时间轴，不能擅自补时区或把有时区时刻并入无时区时刻。
        try:dt=datetime.fromisoformat(x)
        except ValueError:raise Fault("invalid_arguments") from None
        return (dt.astimezone(timezone.utc) if dt.tzinfo is not None else dt).isoformat()
    return x


def fingerprint(name,args,scope,defaults=None):
    # 只能在白名单和参数类型校验后调用。保留字符串编号、布尔型、数组顺序和查询内容。
    tree=_normalize([name,{**(defaults or {}),**args},scope])
    return hashlib.sha256(json.dumps(tree,sort_keys=True,separators=(",",":"),allow_nan=False).encode()).hexdigest()


def loop_reason(entries,limits):
    """比较尾部周期和已批准证据增量。单纯换词、流水号、时间戳均不构成进展。"""
    rows=list(entries)[-limits.window:]
    if not rows or rows[-1][1]:return None
    seq=[r[0] for r in rows]
    if len(rows)>=limits.failures and all(r[2] for r in rows[-limits.failures:]):
        return "consecutive_errors"
    if seq.count(seq[-1])>=limits.repeats:
        return "repeat"
    for width in range(2,len(seq)//2+1):
        if len(set(seq[-width:]))>1 and seq[-width:]==seq[-2*width:-width] and not any(
                e[1] for e in rows[-width:]):
            return "periodic"
    if len(rows)>=limits.stalled and not any(e[1] for e in rows[-limits.stalled:]):
        return "no_progress"
    return None


class Controller:
    """每轮独享。资源池可复用，授权、缓存、熔断和证据集不跨会话。"""
    def __init__(self,limits=None,*,start=None,cancel=None,scope=None,slots=None):
        self.limits=limits or Limits()
        self.start=start if start is not None else time.perf_counter()
        self.end=self.start+self.limits.seconds
        self.cancel=cancel or threading.Event()
        self.scope=scope or {}
        self.slots=slots
        self.calls=self.steps=self.supplements=self.retries=0
        self.history=deque(maxlen=self.limits.window)
        self.proofs=set()
        self.cache={}
        self.breakers={}
        self.queue_ms=0.
        self.stop=None
        self.first_failure=None

    def remaining(self):
        return dict(tools=max(0,self.limits.tools-self.calls),steps=max(0,self.limits.steps-self.steps),
                    supplements=max(0,self.limits.supplements-self.supplements),retries=max(0,self.limits.retries-self.retries),
                    seconds=round(max(0,self.end-time.perf_counter()),4))

    def check(self,deadline=None):
        if self.cancel.is_set():raise Fault("cancelled")
        now=time.perf_counter()
        if now>=self.end:raise Fault("time_budget")
        if deadline is not None and now>=deadline:raise Fault("tool_timeout")

    def begin(self,name,key,supplement=False,timeout=None):
        self.check()
        if self.stop:raise Fault(self.stop)
        if self.steps>=self.limits.steps:raise Fault("step_budget")
        if self.calls>=self.limits.tools:raise Fault("tool_budget")
        if supplement and self.supplements>=self.limits.supplements:raise Fault("supplement_budget")
        self.steps+=1
        self.calls+=1
        self.supplements+=int(supplement)
        now=time.perf_counter()
        seconds=self.limits.tool_seconds if timeout is None else min(timeout,self.limits.tool_seconds)
        return dict(tool_call_id=uuid4().hex,tool=name,fingerprint=key,started_at=time.time(),
                    started=now,deadline=min(now+seconds,self.end),attempts=0,retries=0,release_ms=0.,
                    cache_hit=False,queue_ms=round(self.queue_ms,3),status="queued")

    def blocked(self,name,key,code):
        """被预算或停止信号挡住的决策也需要可追溯，物理尝试次数为零。"""
        self.stop=code
        self.first_failure=self.first_failure or name
        status=("budget" if code.endswith("budget") else "cancelled" if code=="cancelled"
                else "loop" if code in ("no_progress","periodic","repeat") else "failed")
        return dict(tool_call_id=uuid4().hex,tool=name,fingerprint=key,started_at=time.time(),
                    cache_hit=False,queue_ms=round(self.queue_ms,3),attempts=0,retries=0,
                    status=status,error_type=code,new_evidence=0,remaining=self.remaining(),
                    first_failure=self.first_failure,stop_reason=code,latency_ms=0.,
                    total_ms=round((time.perf_counter()-self.start)*1000,3))

    def _failed(self,name):
        n=self.breakers.get(name,(0,0))[0]+1
        self.breakers[name]=(n,time.perf_counter()+self.limits.cooldown if n>=self.limits.failures else 0)
        return n

    def _retry(self,row,code):
        name=row["tool"]
        if code in {"temporary_network","tool_exception","tool_timeout","invalid_output"}:
            n=self._failed(name)
            row["failure_attempt"]=row["attempts"]
        else:return False
        if (code!="temporary_network" or self.retries>=self.limits.retries or n>=self.limits.failures
                or self.calls>=self.limits.tools or self.steps>=self.limits.steps):
            return False
        delay=self.limits.backoff*2**min(row["retries"],6)*random.uniform(.8,1.2)
        if time.perf_counter()+delay>=row["deadline"]:return False
        self.cancel.wait(delay)
        self.check(row["deadline"])
        self.retries+=1
        row["retries"]+=1
        return True

    def attempt(self,row,fn,*args,isolated=False,**kwargs):
        # 仅白名单只读操作使用。失败的重试也占一次物理调用和一个步骤。
        name=row["tool"]
        while True:
            self.check(row["deadline"])
            if self.breakers.get(name,(0,0))[1]>time.perf_counter():raise Fault("circuit_open")
            if row["attempts"]:
                if self.calls>=self.limits.tools:raise Fault("tool_budget")
                if self.steps>=self.limits.steps:raise Fault("step_budget")
                self.calls+=1
                self.steps+=1
            row["attempts"]+=1
            try:
                if isolated:
                    if self.slots is None:raise Fault("tool_exception")
                    result=self.slots.run(fn,args,kwargs,self,row)
                else:
                    result=fn(*args,**kwargs)
                self.check(row["deadline"])
                return result
            except Exception as exc:
                code=classify(exc)
                if not self._retry(row,code):raise

    async def asynchronous(self,row,fn,*args):
        """协作式异步 I/O。退出前等待协程 finally 释放资源，阻塞型算法必须走进程。"""
        self.check(row["deadline"])
        task=asyncio.create_task(fn(*args))
        row["attempts"]+=1
        try:
            while True:
                self.check(row["deadline"])
                await asyncio.wait([task],timeout=min(.02,max(0,row["deadline"]-time.perf_counter())))
                self.check(row["deadline"])
                if task.done():return task.result()
        finally:
            if not task.done():
                task.cancel()
                await asyncio.gather(task,return_exceptions=True)

    def finish(self,row,proofs=(),error=None,insufficient=False):
        # 仅提交与当前授权范围对齐且经上层验证的最小证据键。空证据、失败、重复均不增长。
        new=set(proofs)-self.proofs if not error and not insufficient else set()
        self.proofs.update(new)
        if row["attempts"]:
            if not error:self.breakers.pop(row["tool"],None)
            elif error=="invalid_output" and row.get("failure_attempt")!=row["attempts"]:
                # 输出 Schema 校验在 I/O 结束之后。异常格式也须参与熔断，不能提前清零。
                self._failed(row["tool"])
        self.history.append((row.get("decision",row["fingerprint"]),len(new),bool(error and row["attempts"])))
        reason=loop_reason(self.history,self.limits)
        if error in ("cancelled","time_budget","tool_timeout","step_budget","tool_budget","supplement_budget"):
            reason=error
        # 未进入工具的请求仍扣减步数、记录失败。整批参数拒绝交给原模型的有限纠错预算，
        # 以便逐条反馈 tool_call_id。工具异常与授权拒绝不能混作共享服务故障。
        if reason=="no_progress" and error and not row["attempts"]:reason=None
        if reason:self.stop=reason
        if error and not self.first_failure:self.first_failure=row["tool"]
        state={"tool_timeout":"timeout","cancelled":"cancelled","circuit_open":"circuit_open"}.get(error)
        if error and error.endswith("budget"):state="budget"
        if not state:
            state=("loop" if reason else "failed" if error else "insufficient" if insufficient else
                   "cached" if row["cache_hit"] else "completed")
        row.update(new_evidence=len(new),status=state,error_type=error,stop_reason=reason,
                   first_failure=self.first_failure,remaining=self.remaining(),
                   latency_ms=round(1000*(time.perf_counter()-row.pop("started")),3))
        row.pop("deadline",None)
        row.pop("failure_attempt",None)
        return row
