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
from .governance import active,Controller,Fault,classify,fingerprint
from .isolation import local_capacity


def _version(name,event_id):
    # 只哈希依赖元信息，事件目录、文件路径和历史标签均不进入轨迹。
    from ..evidence.repository import ROOT,CAE,EVENT_FILES
    paths=[ROOT/v for v in FILES.values()]
    if event_id and str(event_id).isascii() and str(event_id).isdigit():
        for path in (ROOT/CAE).glob(f"event_{event_id}_*"):
            paths.extend(path/v for v in EVENT_FILES.values())
    if name in SEARCH:
        paths.extend(sorted(p for p in (ROOT/"knowledge_base").rglob("*") if p.is_file()))
    stamps=[]
    for path in paths:
        try:
            r=path.stat()
            stamps.append((r.st_size,r.st_mtime_ns,r.st_ctime_ns))
        except FileNotFoundError:stamps.append(None)
    return digest(repr(stamps))


def cache_key(s, name, args, event):
    return fingerprint(name,args,dict(run=s["run_id"],user_scope=s["session_id"],event=s["event_id"],
        farm=event.get("farm_id",s["farm_id"]),asset=event.get("asset_id",s["asset_id"]),
        window=event.get("analysis_window"),as_of=s.get("as_of"),version=_version(name,s["event_id"]),
        algorithm="history-gate-v2",mode="history_only"))


def _proofs(result,event_id,denied):
    data=result.get("data",{})
    if isinstance(data,list):
        return {"kb/"+h["chunk_id"] for h in data if h["chunk_id"] not in denied}
    if "base_signal" in data:
        return {"sensor/"+data["base_signal"]+"/"+(data.get("statistics_type") or "")}
    # 聚合后的投影不能再把同一条元数据记作进展。排名按新增特征计，不能靠重排或换措辞获益。
    found={str(event_id)+"/metadata"} if "event_id" in data else set()
    for field in ("offline_prediction","streaming_detection","early_warning","fusion_result"):
        if field in data:found.add(str(event_id)+"/"+field)
    for sensor in data.get("sensor_evidence",{}).get("top_sensors",[]):
        found.add(str(event_id)+"/"+sensor["feature"])
    return found


def _versioned_retrieve(spec,args,event,config,version):
    from ..retrieval.search import default_engine
    # 进程可能跨请求复用。审核资料变化后不能沿用原来进程内的检索快照。
    if getattr(_versioned_retrieve,"stamp",None)!=version:
        default_engine.cache_clear()
        _versioned_retrieve.stamp=version
    return _retrieve(spec,args,event,config)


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


def safe_chunk(hit):
    from ..llm.context import safe_document
    return safe_document(hit)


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
    """白名单先行，已批准的结果才能进入本轮缓存。受信任的进程只接收已校验参数。"""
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
    ctrl=active.get() or Controller(config.limits,slots=local_capacity())
    if spec is None or not spec.read_only:
        error = "tool_not_allowed"
    else:
        try:
            args = spec.normalize(task["args"])
            if "event_id" in args and args["event_id"] != s["event_id"]:
                error = "scope_mismatch"
            elif name=="get_sensor_description" and s["sensor"] and args["sensor"]!=s["sensor"]:
                # 只允许本轮已核验排名内的另一测点。显式点名或延续指代时仍锁定原测点。
                from .memory import FEATURE,REFER
                ranked={h["feature"] for h in s["sensor_evidence"].get("top_sensors",[])}
                if FEATURE.search(s["user_query"]) or REFER.search(s["user_query"]) or args["sensor"] not in ranked:
                    error="scope_mismatch"
        except (ValueError,TypeError):
            error = "invalid_arguments"
    request_key=cache_key(s,name if spec else "unregistered",args if not error else {},event)
    try:
        row=ctrl.begin(name if spec else "unregistered",request_key,task["supplement"],spec.timeout if spec else None)
    except Fault as exc:
        denied=ctrl.blocked(name if spec else "unregistered",request_key,exc.code)
        return dict(result=dict(error=exc.code),stats=stats,tool_history=s["tool_history"]+[
            dict(tool_name=denied.pop("tool"),arguments={},summary={},**denied,
                 execution_time_ms=0.,error_code=exc.code,parameters_valid=False)],
            errors=s["errors"]+[dict(tool=name if spec else "unregistered",code=exc.code)],routing_reason=exc.code)
    denied={x for prev in s.get("retrieval",[]) for x in prev["rejected"]}
    if not error:
        stats["valid_arguments"] += 1
        key = request_key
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
            # 正式注册函数均可由 Windows spawn 按模块名加载。单元测试注入的闭包
            # 可能握有本进程的同步屏障，仅供受控桩使用，不作为业务工具注册。
            isolated="<locals>" not in getattr(spec.handler,"__qualname__","") and getattr(spec.handler,"__name__","")!="<lambda>"
            try:
                if name in SEARCH:
                    stats["rag_calls"] += 1
                    data, info = ctrl.attempt(row,_versioned_retrieve,spec,args,event,config,
                                              _version(name,None),isolated=isolated)
                    stats["reranks"] += int(bool(info["reranker_enabled"]))
                    result = dict(data=data,retrieval=info)
                else:
                    data = ctrl.attempt(row,spec.handler,isolated=isolated,**args)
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
                ctrl.check(row["deadline"])
                if request_key!=cache_key(s,name,args,event):error="source_changed"
                incomplete=isinstance(data,dict) and (data.get("early_warning",{}).get("evidence_available") is False
                           or name=="get_sensor_errors" and not data.get("sensor_evidence",{}).get("top_sensors"))
                if not error and not incomplete and result.get("data") and not (name in SEARCH and (
                        denied.intersection(info["accepted"]) or info["status"]!="sufficient"
                        or any(not safe_chunk(h) for h in data))):
                    # 同一轮内，首次读取元数据前后的范围键都能找到相同结果。
                    # 仅当前 run_id 可复用，其他风场及机组仍会重新校验。
                    cache[request_key] = cache[key] = deepcopy(result)
            except Exception as exc:
                error=classify(exc)
    stats["executions"]+=row["attempts"]
    stats["tool_calls"]+=row["retries"]
    if error:
        result = dict(error=error)
    if name in SEARCH and result.get("retrieval"):
        forbidden=denied|{h["chunk_id"] for h in result["data"] if not safe_chunk(h)}
        if forbidden:
            info=result["retrieval"]
            info["rejected"]=sorted(set(info["rejected"])|forbidden)
            info["accepted"]=[x for x in info["accepted"] if x not in forbidden]
            result["data"]=[x for x in result["data"] if x["chunk_id"] in info["accepted"]]
            if not result["data"]:info["status"]="insufficient_evidence"
    # 判断是否在重复作同一决定，不因首次查到机组元数据而重置循环窗口。
    # 实际复用仍用包含机组、数据版本等完整范围的 request_key。
    row["decision"]=fingerprint(name if spec else "unregistered",args if not error else {},
                                {"run":s["run_id"],"event":s["event_id"]})
    row["cache_hit"]=hit
    row["total_ms"]=round(1000*(perf_counter()-ctrl.start),3)
    ctrl.finish(row,_proofs(result,s["event_id"],denied),error or None,
                insufficient=name in SEARCH and not result.get("data"))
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
    history.update({k:v for k,v in row.items() if k not in {"tool","worker_pid"}})
    history.update(trace_id=s["run_id"],task_id=s["run_id"],run_id=s["run_id"],session_ref=digest(s["session_id"])[:16])
    return dict(stats=stats,tool_cache=cache,result=result,tool_history=s["tool_history"]+[history],
                errors=s["errors"]+([dict(tool=history["tool_name"],code=error)] if error else []),
                routing_reason=result.get("retrieval",{}).get("routing_reason") or task["reason"])
