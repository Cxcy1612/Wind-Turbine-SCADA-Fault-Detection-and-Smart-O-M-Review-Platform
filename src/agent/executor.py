"""受控调用。只缓存本轮已校验的结果，拒绝参数越权、未注册工具和非法返回值。"""
import json
import re
from copy import deepcopy
from time import perf_counter

from jsonschema import Draft202012Validator
from wind_kb_phase2.bridge import event_summary
from ..context.context_builder import retrieval_query
from ..evidence.validators import check_public
from ..evidence.repository import FILES
from .. import tools
from ..retrieval.evidence_gate import in_scope
from ..retrieval.router import MULTI
from ..retrieval.search import _verified_history
from .tool_registry import SEARCH, ToolSpec
from .tracing import digest, safe_args
from .state import AgentState
from .config import AgentConfig


def cache_key(s, name, args, event):
    """聚合调用首次返回后才知道风场和机组，存入时用返回值补齐边界。"""
    return digest(json.dumps([s["run_id"],s["session_id"],s["event_id"],event.get("farm_id",s["farm_id"]),
                              event.get("asset_id",s["asset_id"]),"history_only",name,args],sort_keys=True))


def _covered_result(s,specs,config,name,args,cache):
    """只复用标准聚合工具的同源元数据和 Fusion 投影。独立核验、不同工具实现均重新执行。"""
    if (not config.reuse_aggregate or name not in {"get_event_metadata","get_fusion_result"}
            or s.get("event_evidence_run")!=s["run_id"] or set(args)!={"event_id"}
            or re.search("独立|交叉|重新|再次|单独|分别|复查|另查",s["user_query"])
            or "get_event_evidence" not in specs or specs["get_event_evidence"].handler is not tools.get_event_evidence
            or specs[name].handler is not getattr(tools,name)):
        return None
    event=s["model_evidence"]
    previous=cache.get(cache_key(s,"get_event_evidence",args,event),{}).get("data",{})
    fields=["event_id","asset_id","farm_id","analysis_window"]
    if name=="get_fusion_result":
        fields.append("fusion_result")
    if (any(k not in previous or previous[k]!=event.get(k) for k in fields)
            or previous.get("evidence_source",{}).get("fusion")!=FILES["fusion"]
            or event.get("evidence_source",{}).get("fusion")!=FILES["fusion"]):
        return None
    data={k:deepcopy(previous[k]) for k in fields}
    data["evidence_source"]={"fusion":FILES["fusion"]}
    if Draft202012Validator(specs[name].output_schema).is_valid(data):
        return dict(data=data)
    return None


def _retrieve(spec, args, event, config):
    trace = {}
    params = dict(args,trace=trace,event=event or None)
    if spec.tool_name=="search_knowledge_base":
        params["allow_rerank"] = config.allow_rerank
        if config.retrieval_mode:
            params["mode"]=config.retrieval_mode
        if "sensor_evidence" in event and "fusion_result" in event:
            # 只取已加载快照的白名单摘要，避免再次运行 build_context。
            summary = event_summary(int(event["event_id"]),fetch=lambda _:event)
            params["original"] = args["query"]
            params["query"] = retrieval_query(args["query"],summary,params["mode"])
    if spec.tool_name=="search_historical_cases":
        token = _verified_history.set(params.pop("event"))
        try:
            rows = spec.handler(**params)
        finally:
            _verified_history.reset(token)
    else:
        rows = spec.handler(**params)
    if not Draft202012Validator(spec.output_schema).is_valid(rows):
        raise ValueError
    gate = trace["evidence_gate"]
    denied = {r["chunk_id"] for r in gate["rejected_evidence"]}
    accepted = set(gate["accepted_evidence"]) - denied
    hits = [h for h in rows if h["chunk_id"] in accepted and in_scope(h,event or None)]
    # 丢弃阶段候选全文，拒绝的片段不能进入报告。历史案例必须有已验证的可用时间。
    hits = [h for h in hits if h["source_type"]!="historical_case" or
            (spec.tool_name=="search_historical_cases" and h.get("available_at"))]
    info = {k:trace.get(k) for k in ("query_type","selected_strategy","routing_reason","candidate_count",
            "reranker_enabled","retrieval_latency_ms","cache")}
    # 只记录路由特征与本地枚举。检索关键词、事件扩展词和命中全文不进入工具轨迹。
    info["route_debug"]=dict(requested_mode=args["mode"],effective_mode=params["mode"],
        query_type=info["query_type"],routing_reason=info["routing_reason"],top_k=args["top_k"],
        query_chars=len(args["query"]),multi_source_marker=bool(MULTI.search(args["query"])),
        query_expanded=params["query"]!=args["query"],strategy=info["selected_strategy"],
        reranked=info["reranker_enabled"])
    info.update(accepted=[h["chunk_id"] for h in hits], rejected=sorted(denied),
                reasons=gate["reasons"], status=gate["knowledge_status"] if hits else "insufficient_evidence")
    return hits,info


def execute(s: AgentState, specs: dict[str,ToolSpec], config: AgentConfig) -> dict:
    """失败只返回错误码。软超时在同步调用返回时检查，不启动不可取消的后台推理。"""
    start = perf_counter()
    task = s["current_task"]
    name, stats = task["tool"],dict(s["stats"])
    spec = specs.get(name)
    stats["tool_calls"] += 1
    stats["supplements"] += int(task["supplement"])
    event = s["model_evidence"]
    cache = dict(s["tool_cache"])
    result, args, error, hit = {}, {}, None, False
    covered=None
    if spec is None or not spec.read_only:
        error = "tool_not_allowed"
    else:
        try:
            args = spec.normalize(task["args"])
            if "event_id" in args and args["event_id"] != s["event_id"]:
                error = "scope_mismatch"
            elif name=="get_sensor_description" and s["sensor"] and args["sensor"]!=s["sensor"]:
                error = "scope_mismatch"
        except (ValueError,TypeError):
            error = "invalid_arguments"
    if not error:
        stats["valid_arguments"] += 1
        key = cache_key(s,name,args,event)
        request_key = key
        if key not in cache:
            covered=_covered_result(s,specs,config,name,args,cache)
            if covered:
                cache[key]=covered
        if key in cache:
            hit = True
            stats["duplicates"] += 1
            stats["cache_hits"] += 1
            result = deepcopy(cache[key])
        else:
            stats["executions"] += 1
            try:
                if name in SEARCH:
                    stats["rag_calls"] += 1
                    data, info = _retrieve(spec,args,event,config)
                    stats["reranks"] += int(bool(info["reranker_enabled"]))
                    result = dict(data=data,retrieval=info)
                else:
                    data = spec.handler(**args)
                    if isinstance(data,dict) and "error" in data:
                        code = data["error"]["code"]
                        error = code if re.fullmatch("[a-z_]{1,48}",code) else "tool_error"
                    elif not Draft202012Validator(spec.output_schema).is_valid(data):
                        error = "invalid_output"
                    elif "event_id" in args and (data["event_id"]!=s["event_id"] or
                          any(k in event and event[k]!=data[k] for k in ("farm_id","asset_id","analysis_window"))):
                        error = "scope_mismatch"
                    elif "sensor" in args and data["base_signal"]!=re.sub("_(std|avg|min|max)$","",args["sensor"]):
                        error = "scope_mismatch"
                    else:
                        check_public(data)
                        result = dict(data=data)
                        if "event_id" in data:
                            key = cache_key(s,name,args,data)
                json.dumps(result,allow_nan=False)
                if perf_counter()-start > spec.timeout:
                    error = "tool_timeout"
                if not error:
                    # 同一轮内，首次读取元数据前后的范围键都能找到相同结果。
                    # 仅当前 run_id 可复用，其他风场及机组仍会重新校验。
                    cache[request_key] = cache[key] = deepcopy(result)
            except Exception:
                error = "tool_exception"
    if error:
        result = dict(error=error)
    data = result.get("data",{})
    if "retrieval" in result:
        result["retrieval"]["cache_hit"]=hit
    summary = (dict(count=len(data),strategy=result["retrieval"]["selected_strategy"],
                    reranked=result["retrieval"]["reranker_enabled"],
                    cache=result["retrieval"]["cache"])
               if isinstance(data,list) else dict(fields=list(data)))
    if "retrieval" in result:
        info=result["retrieval"]
        summary.update(route_debug=info.get("route_debug",{}),
                       retrieval_latency_ms=0. if hit else info.get("retrieval_latency_ms"))
    if isinstance(data,dict) and "fusion_result" in data:
        summary["model_status"] = data["fusion_result"]["integrated_final_status"]
    if covered:
        summary["reused_from"]="get_event_evidence"
    history = dict(tool_name=name if spec else "unregistered",arguments=safe_args(args),
                   summary=summary,cache_hit=hit,execution_time_ms=(perf_counter()-start)*1000,
                   error_code=error,parameters_valid=bool(spec and error not in
                       ("invalid_arguments","scope_mismatch","tool_not_allowed")))
    return dict(stats=stats,tool_cache=cache,result=result,tool_history=s["tool_history"]+[history],
                errors=s["errors"]+([dict(tool=history["tool_name"],code=error)] if error else []),
                routing_reason=result.get("retrieval",{}).get("routing_reason") or task["reason"])
