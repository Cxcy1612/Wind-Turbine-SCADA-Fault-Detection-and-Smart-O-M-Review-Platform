"""模型提案和工具请求不具有权限。仅本地已解析的事件、测点及审核范围有效。"""
import re
from ..llm.base import LLMError,decode,encode,payload
from ..llm.context import snapshot,check_outbound,knowledge,evidence,locks,sensitive,INJECTION,evidence_requirements
from ..llm.context import report_anchors
from ..llm.knowledge_claims import knowledge_anchors
from ..llm.selection import selection_options
from ..llm.schemas import selection_schema
from ..llm.prompts import STRUCTURED_REPORT_PROMPT
from ..llm.validation import allowed_ids
from ..retrieval.router import MISSING
from ..llm.prompts import SYSTEM,PLAN_PROMPT,DECIDE,REPORT_PROMPT,REPAIR_DECISION
from ..llm.schemas import INTENTS,PLAN,Decision,parse_decision,structured,parse_report
from .memory import EVENT,FEATURE
from .planner import task
from .tool_registry import SEARCH


def check_pairs(messages):
    """发送前校验 assistant 调用与随后 tool 消息逐项配对，错误时拒绝出站。"""
    pending=[]
    seen=set()
    for msg in messages:
        if msg["role"]=="tool":
            if not pending or pending.pop(0)!=msg.get("tool_call_id"):
                raise LLMError("tool_pair_mismatch")
        elif pending:
            raise LLMError("tool_pair_mismatch")
        elif msg["role"]=="assistant":
            for call in msg.get("tool_calls",[]):
                cid=call.get("id")
                if not cid or cid in seen:
                    raise LLMError("tool_pair_mismatch")
                seen.add(cid)
                pending.append(cid)
    if pending:
        raise LLMError("tool_pair_mismatch")
    return len(seen)


def preview(msg,decision,specs):
    """白名单投影。只在本次终端显示控制值、已注册工具和有限的通用中文词语。"""
    text=msg.get("content")
    view={"content_length":len(text) if isinstance(text,str) else 0,"tool_calls":[]}
    for position,call in enumerate((msg.get("tool_calls") or [])[:64],1):
        fn=call.get("function") if isinstance(call,dict) else None
        name=fn.get("name") if isinstance(fn,dict) else None
        allowed=isinstance(name,str) and name in specs
        fields=[]
        if allowed and isinstance(fn.get("arguments"),str) and len(fn["arguments"])<=5000:
            try:
                # 调试只展示 Schema 已公开的参数名，不展示模型给出的值或未知键。
                keys=decode(fn["arguments"]).keys()
                fields=sorted(keys & specs[name].input_schema["properties"].keys())
            except (TypeError,ValueError,RecursionError):
                pass
        view["tool_calls"].append({"position":position,"name":name if allowed else "[未授权]",
                                   "argument_fields":fields,"arguments":"[隐藏]"})
    if decision.action and decision.kind in ("json","markdown_json"):
        view["content"]={"action":decision.action}
    elif decision.kind=="empty":
        view["content"]="[空内容]"
    elif decision.kind=="natural_language" and not sensitive(text) and not INJECTION.search(text):
        # 不复制任意自然语言，保留与提前写报告有关的关键词，屏蔽数值、路径与身份信息。
        tokens=re.findall("事件|机组|分析|检测|结果|证据|离线|流式|冲突|需要|人工复核|工具|建议|说明|报告|知识|预警",text)
        view["content"]="…".join(tokens[:16]) or "[普通文本已隐藏]"
    elif decision.error and isinstance(text,str) and not sensitive(text):
        # 损坏的 JSON 仅显示标点轮廓。即使解析失败，也不回显用户文本、路径或值。
        view["content"]=re.sub(r'[^{}\[\]":,\x60]+',"…",text[:160])
    else:
        view["content"]="[已隐藏]"
    return view


class Dialogue:
    """仅在一次图调用期间持有协议消息。原始响应、思考字段、未校验文本均不进入检查点或日志。"""
    def __init__(self,client,specs,tracker,config):
        self.client,self.specs,self.tracker,self.config=client,specs,tracker,config
        self.tools=[spec.function_schema() for spec in specs.values()]
        self.history=[]
        self.sent=0
        self.ids=set()
        self.pending=[]
        self.candidate=None
        self.sent_options=None
        self.last_decision=None
        self.last_preview={}
        self.sent_pairs=0

    def prepare(self,s,stage):
        remaining=self.tracker.remaining()
        remaining.update(tools=self.config.max_tool_calls-s["stats"]["tool_calls"],
                         supplements=self.config.max_supplements-s["stats"]["supplements"])
        ctx=snapshot(s,remaining)
        if stage in ("plan","decide","decision_repair"):
            ctx["evidence_requirements"]=evidence_requirements(s)
        if stage=="decide" and s["search_reminder"] and ctx["evidence_requirements"]["missing_search"]:
            ctx["evidence_gap"]="上次结束请求未获通过，本问题要求的资料尚未核查，请按需调用已授权的检索工具。"
        if stage=="decision_repair":
            previous=s["decision_records"][-1]
            ctx["decision_error"]={k:previous[k] for k in ("error_code","rule")}
        if stage=="plan":
            ctx.update(intent_options=list(INTENTS),available_tools={k:v.description for k,v in self.specs.items()})
            ctx["completed_tools"]=[h["tool_name"] for h in s["tool_history"]]
        elif stage=="report" and self.tracker.cfg.report_mode=="structured":
            records=s.get("validation_records",[])
            options=selection_options(s)
            # 知识只传一次。只在本地核验动态 Schema，不假设服务端接受新参数。
            ctx.pop("retrieved_knowledge",None)
            ctx.update(report_options=options,selection_schema=selection_schema(options),
                       validation_errors=records[-1]["validation_errors"] if records else [])
            self.sent_options=options
        elif stage=="report":
            # 只回传受控的错误类型、字段和修复提示。失败的草稿不会作为下一次请求的输入。
            records=s.get("validation_records",[])
            ctx.update(locked_facts=locks(s),validation_errors=records[-1]["validation_errors"] if records else [])
            ctx.update(allowed_evidence_ids=allowed_ids(s),report_anchors=report_anchors(s))
            if records and "verified_citations" in records[-1]:
                ctx.update(text_repair_only=True,verified_citations=records[-1]["verified_citations"])
                ctx["retrieved_knowledge"]={key:v for key,v in ctx["retrieved_knowledge"].items()
                                           if key in ctx["verified_citations"]}
            # 局部修复不能新引资料。若首次漏引支撑该关系的 K，则要求重新输出完整引用。
            ctx["knowledge_anchors"]=knowledge_anchors(s,ctx.get("verified_citations"))
        prompt={"plan":PLAN_PROMPT,"decide":DECIDE,"decision_repair":REPAIR_DECISION,"report":REPORT_PROMPT}[stage]
        if stage=="report" and self.tracker.cfg.report_mode=="structured":
            prompt=STRUCTURED_REPORT_PROMPT
        messages=[{"role":"system","content":SYSTEM+"\n"+prompt},{"role":"user","content":encode(ctx)}]
        if stage=="decide":
            messages.extend(self.history)
        elif stage=="report" and len(self.history)>self.sent:
            # 只剩最后一次请求时，报告请求仍需成对传回尚未发送的调用和结果。
            messages.extend(self.history[self.sent:])
        body=payload(self.tracker.cfg,messages,self.tools if stage=="decide" else None)
        check_outbound(body)
        return body

    def request(self,s,stage,*,local_finish_ready=False):
        body=self.prepare(s,stage)
        self.sent_pairs=check_pairs(body["messages"])
        reserve={}
        if stage in ("plan","decide","decision_repair"):
            # 包括网络重试在内，不允许决策侵占最后一个报告请求。纠正还需留出当前报告的输入输出空间。
            reserve["reserve_calls"]=1
            if stage=="decision_repair":
                reserve["reserve_input"]=self.tracker.estimate(self.prepare(s,"report"))+64
                reserve["reserve_output"]=self.tracker.cfg.per_request_tokens
        result=self.tracker.invoke(self.client,body,stage,local_finish_ready=local_finish_ready,**reserve)
        if stage in ("decide","report"):
            self.sent=len(self.history)
        return result

    def plan(self,s):
        proposal=structured(self.request(s,"plan"),PLAN)
        if (set(proposal["proposed_tools"])-self.specs.keys() or sensitive(encode(proposal))
                or INJECTION.search(encode(proposal))):
            raise LLMError("invalid_plan")
        return proposal

    def decide(self,s,*,repair=False,local_finish_ready=False):
        self.last_decision=None
        self.last_preview={}
        self.sent_pairs=0
        msg=self.request(s,"decision_repair" if repair else "decide",local_finish_ready=local_finish_ready)
        if msg.get("tool_calls"):
            # 原生调用优先于 content，纠正通道没有任何业务工具权限。
            decision=(Decision("tool_calls",error="unexpected_tool_calls",rule="repair_action_only")
                      if repair else Decision("tool_calls",action="tools"))
        else:
            decision=parse_decision(msg.get("content"))
            if repair and decision.kind=="natural_language":
                decision=Decision("natural_language",error="not_control_json",rule="repair_action_only")
        self.last_decision=decision
        if self.tracker.cfg.debug_decision:
            self.last_preview=preview(msg,decision,self.specs)
        if decision.action!="tools":
            return decision
        batch=msg["tool_calls"]
        if len(batch)>64:
            raise LLMError("oversized_batch")
        for call in batch:
            if not isinstance(call,dict) or not isinstance(call.get("id"),str):
                raise LLMError("invalid_call_id")
            cid=call["id"]
            if not re.fullmatch(r"[a-zA-Z0-9._:-]{1,128}",cid) or cid in self.ids or sensitive(cid):
                raise LLMError("invalid_call_id")
            self.ids.add(cid)
        self.pending=batch
        return decision

    def authorize(self,s,call):
        fn=call.get("function")
        if not isinstance(fn,dict) or call.get("type")!="function":
            raise LLMError("malformed_tool")
        name=fn.get("name")
        if not isinstance(name,str) or name not in self.specs or not self.specs[name].read_only:
            raise LLMError("tool_not_allowed")
        try:
            raw=fn["arguments"]
            if not isinstance(raw,str) or len(raw)>5000:
                raise ValueError
            args=self.specs[name].normalize(decode(raw))
        except (ValueError,TypeError,KeyError,RecursionError):
            raise LLMError("invalid_arguments") from None
        if "event_id" in args and args["event_id"]!=s["event_id"]:
            raise LLMError("scope_mismatch")
        if "event_id" in args and not s["explicit_event"] and (s["guard_intent"]=="knowledge_query"
                or (s["guard_intent"]=="sensor_analysis" and s["sensor"])):
            raise LLMError("scope_mismatch")
        if "sensor" in args:
            known={h["feature"] for h in s["sensor_evidence"].get("top_sensors",[])}
            if args["sensor"] not in known|{s["sensor"]}:
                raise LLMError("scope_mismatch")
        if name in SEARCH:
            q=args["query"]
            if sensitive(q) or INJECTION.search(q):
                raise LLMError("unsafe_query")
            if any((a or b).lstrip("0")!=s["event_id"] for a,b in EVENT.findall(q)):
                raise LLMError("scope_mismatch")
            if name=="search_historical_cases" and s["guard_intent"]!="historical_case_query":
                raise LLMError("scope_mismatch")
            if s["guard_intent"]=="historical_case_query" and name!="search_historical_cases":
                raise LLMError("scope_mismatch")
            if s["guard_intent"] in {"data_quality_query","historical_case_query"} or MISSING.search(s["user_query"]):
                args["query"]=s["user_query"]
            if s["sensor"] and any(m.group().lower()!=s["sensor"]
                                   for m in FEATURE.finditer(q)):
                raise LLMError("scope_mismatch")
        return task(name,args,"模型请求已通过参数和范围检查")

    def batch(self,s):
        """逐项保留调用标识。非法请求只回传受控错误，不回显不可信函数名或参数。"""
        jobs,wire=[],[]
        for call in self.pending:
            cid=call["id"]
            try:
                job=self.authorize(s,call)
                wire.append(dict(id=cid,type="function",function=dict(name=job["tool"],arguments=encode(job["args"]))))
            except LLMError as error:
                job=task("unregistered",{},error.code)
                wire.append(dict(id=cid,type="function",function=dict(name="denied",arguments="{}")))
            jobs.append(dict(job,call_id=cid))
        self.history.append(dict(role="assistant",content=None,tool_calls=wire))
        self.pending=[]
        return jobs

    def feedback(self,s,job,error):
        """每个 tool_call_id 对应一条消息，失败只反馈安全错误码。"""
        if error:
            msg={"error":error}
        else:
            # 回传当前工具的贡献，快照另带累计证据，避免把上一条检索误作本次结果。
            fields={"get_event_metadata":"06","get_offline_prediction":"01","get_streaming_episodes":"02",
                    "get_early_warning":"03","get_fusion_result":"04","get_sensor_errors":"05",
                    "get_sensor_description":"7","get_event_evidence":"0123456"}
            refs=fields.get(job["tool"],"")
            hits=s["retrieval"][-1]["accepted"] if job["tool"] in SEARCH else []
            msg=dict(evidence={key:v for key,v in evidence(s).items() if key[1:] in refs},
                     knowledge={k:h["content"][:240] for k,h in knowledge(s).items() if h["chunk_id"] in hits},
                     status=s["evidence_status"],review=s["requires_human_review"])
        self.history.append(dict(role="tool",tool_call_id=job["call_id"],content=encode(msg)))

    def report(self,s):
        self.candidate=None
        raw=parse_report(self.request(s,"report"))
        records=s.get("validation_records",[])
        if (self.tracker.cfg.report_mode=="legacy" and records and "verified_citations" in records[-1]
                and set(raw)=={"analysis","advice"}):
            # 只接受精确的双文本补丁。若模型回传完整报告，不能覆盖它的字段来掩盖篡改。
            raw=dict(raw,facts=locks(s),citations=list(records[-1]["verified_citations"]))
        self.candidate=raw
