"""每轮共用一个预算，包含失败尝试和重试。估算值只用于限流，不算作账单。"""
from time import perf_counter,sleep
import re
import random
from ..agent.governance import active
from .base import LLMError,encode
from .config import LLMConfig
from .context import sensitive

NA = "unavailable"
FIELDS = ("prompt_tokens","completion_tokens","total_tokens","cached_tokens")
REMOTE_LIMIT = 5


def usage_fields(usage: dict) -> dict:
    obj = usage.copy() if isinstance(usage,dict) else {}
    detail = obj.get("prompt_tokens_details")
    obj["cached_tokens"] = obj.get("prompt_cache_hit_tokens",
        detail.get("cached_tokens") if isinstance(detail,dict) else obj.get("cached_tokens"))
    return {f:obj[f] if type(obj.get(f)) is int and obj[f]>=0 else NA for f in FIELDS}


def summarize_calls(calls: list[dict], *, remote: bool) -> dict:
    """可重算旧轨迹。仅累计提供方返回的非负整数，不把限流估算或缓存命中加进账单。"""
    sums={}
    for field in FIELDS:
        known=[c[field] for c in calls if type(c.get(field)) is int and c[field]>=0]
        sums[field]=sum(known) if known and len(known)==len(calls) else NA
        sums["known_"+field]=sum(known)
    unknown=sum(any(type(c.get(k)) is not int or c[k]<0 for k in FIELDS[:3]) for c in calls)
    retries=[c for c in calls if c["attempt"]>1]
    reports=[c for c in calls if c["stage"]=="report"]
    second=next((i for i,c in enumerate(reports) if i and c["attempt"]==1),len(reports))
    return dict(llm_calls=len(calls),logical_llm_calls=len(calls)-len(retries),
                api_attempts=len(calls) if remote else 0,retries=len(retries),
                timeout_count=sum(c["error_code"]=="timeout" for c in calls),
                unknown_usage_calls=unknown,usage_complete=bool(calls) and unknown==0,
                retry_latency_ms=sum(c["latency_ms"] for c in retries),
                report_regeneration_latency_ms=sum(c["latency_ms"] for c in reports[second:]),
                **sums,calls=calls)


class UsageTracker:
    def __init__(self, config: LLMConfig, run_id: str, start: float):
        self.cfg,self.run_id,self.start = config,run_id,start
        self.calls,self.retries = [],0
        self.in_used = self.out_used = self.total_used = 0
        self.preview = []
        self.remote=config.provider=="deepseek" and not config.dry_run

    def remaining(self) -> dict:
        c = self.cfg
        # 离线测试可模拟更长的计划，真实客户端不允许通过上调配置越过物理上限。
        limit=min(c.max_llm_calls,REMOTE_LIMIT) if self.remote else c.max_llm_calls
        return dict(llm=max(0,limit-len(self.calls)),input=max(0,c.max_input_tokens-self.in_used),
                    output=max(0,c.max_output_tokens-self.out_used),total=max(0,c.max_total_tokens-self.total_used),
                    seconds=round(max(0,c.max_execution_time-(perf_counter()-self.start)),3))

    def summary(self):
        return dict(summarize_calls(self.calls,remote=self.remote),
                    token_source="provider" if self.remote else "mock",
                    estimated_budget_charge=self.total_used if not self.remote else None)

    @staticmethod
    def estimate(body):
        return len(encode(body).encode("utf8"))+128+16*len(body["messages"])

    def invoke(self, client, body, stage, *, reserve_calls=0, reserve_input=0, reserve_output=0,
               local_finish_ready=False):
        self.remote=client.provider=="deepseek"
        # 缺失密钥时没有 HTTP 尝试，不应计入已发请求。
        if hasattr(client,"preflight"):
            client.preflight()
        attempts=1 if stage=="decision_repair" else self.cfg.max_retries+1
        logical_index=len(self.calls)-self.retries+1
        for attempt in range(attempts):
            ctrl=active.get()
            if ctrl:ctrl.check()
            rem = self.remaining()
            if ctrl:rem["seconds"]=min(rem["seconds"],max(0,ctrl.end-perf_counter()))
            if not rem["seconds"]:
                raise LLMError("time_budget")
            if rem["llm"]<=reserve_calls:
                raise LLMError("llm_budget")
            # UTF-8 字节数加协议余量，作为未取得 usage 时的保守预留。
            estimate = self.estimate(body)
            limit = min(self.cfg.per_request_tokens,rem["output"]-reserve_output,
                        rem["total"]-estimate-reserve_input-reserve_output)
            if stage=="decision_repair":
                limit=min(limit,64)
            if estimate+reserve_input>rem["input"] or limit<1:
                raise LLMError("token_budget")
            request = dict(body,max_tokens=limit)
            if self.cfg.dry_run:
                self.preview.append(dict(stage=stage,bytes_utf8=len(encode(request).encode()),payload=request))
            if attempt:
                self.retries+=1
            start = perf_counter()
            raw,error = {},None
            try:
                raw = client.complete(request,min(self.cfg.request_timeout,rem["seconds"]))
                if not isinstance(raw,dict):
                    raw = {}
                    raise LLMError("invalid_response")
            except LLMError as exc:
                error = exc if (re.fullmatch("[a-z0-9_]{1,48}",exc.code)
                                and not sensitive(exc.code)) else LLMError("client_error")
            except TimeoutError:
                error = LLMError("timeout",True)
            except Exception:
                error = LLMError("transport")
            ms = (perf_counter()-start)*1000
            values = usage_fields(raw.get("usage") if client.provider=="deepseek" else {})
            def charge(key, fallback):
                return fallback if values[key]==NA else values[key]
            inp,out = charge("prompt_tokens",estimate),charge("completion_tokens",limit)
            self.in_used+=inp
            self.out_used+=out
            self.total_used+=charge("total_tokens",inp+out)
            finish=NA
            try:
                choice=raw["choices"][0]
                msg=choice["message"]
                finish=choice["finish_reason"]
                calls=msg.get("tool_calls")
                if calls is None:
                    calls=[]
                if (msg.get("role")!="assistant" or finish not in ("stop","tool_calls")
                        or not isinstance(calls,list) or bool(calls)!=(finish=="tool_calls")):
                    raise ValueError
            except (TypeError,KeyError,AttributeError,IndexError,ValueError):
                # 只保留已知协议枚举，不记录不可信的任意文本。
                finish=finish if finish in ("length","content_filter","insufficient_system_resource","aborted","stop","tool_calls") else NA
                calls=[]
                error=error or LLMError("invalid_response")
            # 模型回包可能包含版本别名，仅采纳安全的模型标识。Mock 永不冒充真实模型。
            model=raw.get("model")
            if not isinstance(model,str) or not re.fullmatch(r"[\w.-]{1,96}",model) or sensitive(model):
                model=self.cfg.model
            self.calls.append(dict(model=model if client.provider=="deepseek" else "mock",
                run_id=self.run_id,llm_call_index=len(self.calls)+1,attempt=attempt+1,
                logical_call_index=logical_index,remaining_before=rem["llm"],remaining_after=rem["llm"]-1,
                reserved_calls=reserve_calls,request_timeout_s=min(self.cfg.request_timeout,rem["seconds"]),
                stage=stage,latency_ms=ms,finish_reason=finish,tool_call_count=len(calls),
                error_code=error.code if error else None,**values))
            if self.in_used>self.cfg.max_input_tokens or self.out_used>self.cfg.max_output_tokens or self.total_used>self.cfg.max_total_tokens:
                raise LLMError("token_budget")
            if ctrl:ctrl.check()
            if not self.remaining()["seconds"]:
                raise LLMError("time_budget")
            if not error:
                return msg
            # 此时超时的请求已入账。证据齐全时将末尾额度留给报告和可能的校验修复。
            if stage=="decide" and local_finish_ready and error.code=="timeout" and self.remaining()["llm"]<=2:
                raise error
            if not error.retryable or attempt+1>=attempts:
                raise error
            # 额度不足时连退避也不等待。单次模型尝试与工具重试分别计数。
            if self.remaining()["llm"]<=reserve_calls:raise LLMError("llm_budget")
            delay=min(.25*2**attempt*random.uniform(.8,1.2),self.remaining()["seconds"])
            if ctrl:
                ctrl.cancel.wait(min(delay,max(0,ctrl.end-perf_counter())))
                ctrl.check()
            else:sleep(delay)
