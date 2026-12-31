"""独立 Phase 4B 图。规则路径和模型路径共用 4A 执行器、证据校验器和会话机制。"""
import re
from time import perf_counter
from contextlib import nullcontext
from threading import RLock
from .turns import RunField, current_run
from langgraph.graph import StateGraph,START,END

from ..llm.answer_validator import render,validate_answer
from ..llm.base import LLMError
from ..llm.config import LLMConfig
from ..llm.context import clean_question,knowledge,evidence,safe_document,INJECTION,sensitive
from ..llm.context import evidence_requirements,warning_snapshot
from ..llm.selection import validate_selection,evidence_seal
from ..llm.deepseek_client import DeepSeekClient
from ..llm.mock_client import MockClient
from ..llm.usage_tracker import UsageTracker
from .governance import entered_at,active,Fault
from ..llm.validation import ValidationError,debug_view,validation_record,diagnostics
from . import planner,memory,router,evidence_validator
from .executor import execute
from .graph import Workflow,finalize
from .llm_planner import Dialogue
from .state import AgentState
from .tool_registry import SEARCH
from .tracing import record


class LLMState(AgentState,total=False):
    event_evidence_run: str | None
    warning_binding: dict | None
    report_mode: str
    report_protocol: str
    evidence_seal: str
    report_provenance: dict
    mode: str
    provider: str
    next_node: str
    guard_intent: str
    llm_plan_data: dict
    plan_versions: list
    answer_errors: list
    validation_records: list
    decision_records: list
    search_reminder: bool
    fallback_reasons: list
    generation: str
    usage: dict
    citations: dict
    dry_run: list
    batch_errors: list
    rule_path: bool
    denied: str
    call_ids: list


def go(node,**kwargs):
    return dict(next_node=node,**kwargs)


def build_workflow(mode="rule",config=None,llm=None,client=None):
    if mode=="rule":
        return Workflow(config)
    return LLMWorkflow(mode,config,llm or LLMConfig(),client)


class LLMWorkflow(Workflow):
    tracker = RunField()
    dialogue = RunField()
    _previews = RunField()
    _decision_previews = RunField()

    def __init__(self,mode,config,llm,client=None):
        if mode not in {"llm_report","llm_agent"}:
            raise ValueError("未知执行模式")
        if llm.provider=="deepseek" and not llm.allow_remote and not llm.dry_run:
            raise ValueError("真实模型须显式指定 --allow-remote，预览请使用 --dry-run")
        self.mode,self.llm=mode,llm
        # 外部注入的测试客户端可能按序消费可变脚本。仅这些实例保留整个调用的互斥。
        self._custom_client_guard = RLock() if client is not None else None
        self.client=MockClient() if llm.dry_run else (client or (
            DeepSeekClient(llm) if llm.provider=="deepseek" else MockClient()))
        if self.client.provider=="deepseek" and (not llm.allow_remote or llm.provider!="deepseek"):
            raise ValueError("未授权远端客户端")
        super().__init__(config)

    def run(self,query,event_id=None,session_id=None,*,cancel=None):
        clock=entered_at.set(entered_at.get() or perf_counter())
        token = current_run.set({})
        try:
            if session_id is not None and (not isinstance(session_id,str) or sensitive(session_id)):
                raise ValueError("会话标识无效")
            with self._custom_client_guard or nullcontext():
                result=super().run(clean_question(query),event_id,session_id,cancel=cancel)
            result["usage"]["total_latency_ms"]=result["latency_ms"]
            if self.llm.debug_validation:
                result["validation_debug"]=self._previews
            if self.llm.debug_decision:
                result["decision_debug"]=self._decision_previews
            return result
        finally:
            current_run.reset(token)
            entered_at.reset(clock)

    def parse_request(self,s):
        self._previews=[]
        self._decision_previews=[]
        self.tracker=UsageTracker(self.llm,s["run_id"],s["started"])
        self.dialogue=Dialogue(self.client,self.specs,self.tracker,self.config)
        return go("resolve_context",**memory.parse_request(s),mode=self.mode,provider=self.client.provider,
                  llm_plan_data={},plan_versions=[],answer_errors=[],validation_records=[],fallback_reasons=[],generation="",
                  usage={},citations={},dry_run=[],rule_path=self.mode=="llm_report",batch_errors=[],
                  denied="",call_ids=[],guard_intent="unknown",decision_records=[],search_reminder=False,
                  event_evidence_run=None,warning_binding=None,report_mode=self.llm.report_mode,report_provenance={},
                  report_protocol="selection_v2" if self.llm.report_mode=="structured" else "legacy",evidence_seal="")

    def resolve_context(self,s):
        return go("build_llm_context",**memory.resolve_context(s))

    def build_llm_context(self,s):
        hint=planner.classify(s)
        # 追问能否证明故障时需要重新取证。不能把上轮测点说明充当物理诊断。
        if re.search(r"(证明|确定|断定|确认).{0,8}(故障|损坏)",s["user_query"]):
            hint="fault_explanation"
        new=dict(intent=hint,guard_intent=hint)
        if s["user_query"]=="输入含敏感信息，已屏蔽" or INJECTION.search(s["user_query"]):
            return go("local_report",**new,stop_reason="out_of_domain",evidence_status="out_of_domain")
        # 只把规则分类用于缺参、领域与访问控制。模型路径不读取规则生成的工具序列。
        needs=hint in planner.NEEDS_EVENT or (hint=="sensor_analysis" and not s["sensor"])
        if hint in {"out_of_domain","unknown"} or s["clarification"] or (needs and not s["event_id"]):
            return go("local_report",**new,**planner.plan({**s,**new}))
        return go("rule_plan" if s["rule_path"] else "llm_plan",**new)

    def rule_plan(self,s):
        jobs=planner.plan(s)
        return go("local_report" if jobs.get("stop_reason") else "check_budget",**jobs)

    def llm_plan(self,s):
        p=self.dialogue.plan(s)
        changes=dict(llm_plan_data=p,plan_versions=s["plan_versions"]+[p],
                     routing_reason="已校验结构化任务计划")
        if p["needs_clarification"]:
            return go("local_report",**changes,stop_reason="missing_context",
                      clarification="请补充任务所需的事件编号、测点或具体问题。")
        return go("llm_decide",**changes)

    def llm_decide(self,s):
        return self._route_decision(s,repair=False)

    def repair_decision(self,s):
        return self._route_decision(s,repair=True)

    def _route_decision(self,s,*,repair):
        req=evidence_requirements(s)
        # 仅当取证确实完成且没有错误或缺口，才能用本地判定替代一次超时后的决策重试。
        ready=(not repair and bool(s["tool_history"]) and not s["pending_tasks"]
               and not s["errors"] and not s["batch_errors"] and not s["fallback_reasons"]
               and s["evidence_status"] in ("sufficient","conflicting_evidence")
               and not req["missing_evidence"] and not req["missing_search"]
               and (req["policy"] not in ("domain_knowledge","historical_cases") or bool(knowledge(s))))
        try:
            d=self.dialogue.decide(s,repair=repair,local_finish_ready=ready)
        except LLMError as error:
            if error.code!="timeout" or not ready or not 1<=self.tracker.remaining()["llm"]<=2:
                raise
            # 超时不是模型的 finish。仍走原有证据检查和独立报告生成，未经校验内容不能输出。
            result=self.finish_evidence(s)
            if result["next_node"]=="llm_generate_report":
                result["routing_reason"]="决策超时，本轮已通过本地取证检查，保留报告与修复额度"
            return result
        remaining=self.tracker.remaining()
        if d.error:
            corrected=repair or any(row["stage"]=="decision_repair" for row in s["decision_records"])
            if (not corrected and remaining["llm"]>=2 and remaining["seconds"]>0
                    and remaining["output"]>self.llm.per_request_tokens and s["current_step"]+5<s["max_steps"]):
                return go("repair_decision",routing_reason="控制格式异常，保留报告额度并纠正一次")
            return self.fallback(s,d.error)
        if d.action=="tools":
            return go("validate_tool_calls",routing_reason="模型请求执行工具")
        if d.action=="clarify":
            return go("local_report",stop_reason="missing_context",clarification="请明确需要复核的事件或测点。",
                      routing_reason="模型请求补充信息，本地生成澄清问题")
        if d.action=="replan":
            if remaining["llm"]<3:
                return self.fallback(s,"llm_budget")
            return go("llm_plan",routing_reason="模型请求根据现有证据修订计划")
        # stop 只说明传输结束。自然语言不进入 history、报告或修复提示，结束取证仍需本地审核。
        req=evidence_requirements(s)
        if (req["missing_search"] and not req["missing_evidence"] and not s["search_reminder"]
                and not s["errors"] and not s["batch_errors"] and remaining["llm"]>=2
                and s["stats"]["tool_calls"]<self.config.max_tool_calls):
            return go("llm_decide",search_reminder=True,routing_reason="问题明确需要资料，提示模型尚有检索缺口")
        result=self.finish_evidence(s)
        if result["next_node"]=="llm_generate_report":
            result["routing_reason"]=("隔离未校验的普通文本，本地证据满足取证要求，另行生成报告"
                                      if d.kind=="natural_language" else "完成决策及本地证据检查通过，独立生成报告")
        elif "routing_reason" not in result:
            result["routing_reason"]="依据已核查的工具结果本地结束"
        return result

    def validate_tool_calls(self,s):
        jobs=self.dialogue.batch(s)
        return go("check_budget",pending_tasks=jobs,task_plan=s["task_plan"]+jobs,
                  routing_reason="逐项校验工具白名单、事件与测点")

    def check_budget(self,s):
        job=dict(s["pending_tasks"][0])
        tool=job["tool"]
        denied=job["reason"] if tool=="unregistered" else ""
        if not s["rule_path"]:
            job["supplement"]=tool in SEARCH and s["stats"]["rag_calls"]>0
            if (tool in SEARCH and s["event_id"] and not s["model_evidence"] and
                    (s["explicit_event"] or s["guard_intent"] in planner.NEEDS_EVENT)):
                denied="missing_boundary"
            # 冲突后仍可继续读不同来源，原始融合结论和人工复核要求由 Gate 锁定。
        if s["stats"]["tool_calls"]>=self.config.max_tool_calls:
            denied="tool_budget"
        elif job["supplement"] and s["stats"]["supplements"]>=self.config.max_supplements:
            denied="supplement_budget"
        elif s["no_progress"]>=self.llm.max_no_progress:
            denied="no_progress"
        if denied in {"tool_budget","supplement_budget","no_progress"}:
            if not s["rule_path"]:
                for pending in s["pending_tasks"]:
                    self.dialogue.feedback(s,pending,denied)
            return go("local_report",stop_reason=denied,requires_human_review=True,
                      evidence_status="conflicting_evidence" if s["model_conflict"] else "insufficient_evidence")
        return go("execute_tools",current_task=job,pending_tasks=s["pending_tasks"][1:],denied=denied)

    def execute_tools(self,s):
        if not s["denied"]:
            change=execute(s,self.specs,self.config)
        else:
            error=s["denied"]
            ctrl=active.get()
            if ctrl:
                from .governance import fingerprint
                denied=ctrl.begin("unregistered",fingerprint("denied",{"reason":error},ctrl.scope))
                ctrl.finish(denied,error=error)
            history=dict(tool_name=s["current_task"]["tool"],arguments={},summary={},cache_hit=False,
                         execution_time_ms=0.,error_code=error,parameters_valid=False)
            if ctrl:history.update({k:v for k,v in denied.items() if k!="tool"})
            change=dict(result={"error":error},stats=dict(s["stats"],tool_calls=s["stats"]["tool_calls"]+1),
                        tool_history=s["tool_history"]+[history],routing_reason="请求未通过本地授权")
        cid=s["current_task"].get("call_id")
        if cid:
            change["tool_history"][-1]["tool_call_id"]=cid
            change["call_ids"]=s["call_ids"]+[cid]
        # 在发送、引用或降级渲染之前隔离含可疑指令的片段。
        if "retrieval" in change["result"]:
            result=change["result"]
            # 将本轮检索通过清单绑定到运行与事件。仅用于本地复核，不向模型发送会话标识。
            result["retrieval"]=dict(result["retrieval"],run_id=s["run_id"],event_id=s["event_id"])
            rejected=[h["chunk_id"] for h in result["data"] if not safe_document(h)]
            if rejected:
                info=result["retrieval"]
                result["data"]=[h for h in result["data"] if h["chunk_id"] not in rejected]
                info["rejected"]+=rejected
                info["accepted"]=[k for k in info["accepted"] if k not in rejected]
                if not info["accepted"]:
                    info["status"]="insufficient_evidence"
                info["reasons"]=["含不可信指令的片段已隔离"]
        return go("update_evidence",**change)

    def update_evidence(self,s):
        change=evidence_validator.update_evidence(s)
        if "model_evidence" in change:
            change["event_evidence_run"]=s["run_id"]
            data=s["result"]["data"]
            if "early_warning" in data:
                change["warning_binding"]=warning_snapshot(data,s["run_id"])
        if "base_signal" in s["result"].get("data",{}):
            # 模型从刚取得的排名里选定了一个测点，本轮最初可以没有显式测点。
            change["sensor"]=s["current_task"]["args"]["sensor"]
        elif "sensor_evidence" in change and s["sensor_evidence"].get("description"):
            change["sensor_evidence"]=dict(change["sensor_evidence"],description=s["sensor_evidence"]["description"])
        if "retrieval" in change:
            # 同一轮出现过拒绝记录的片段，后续即便换词命中也不得进入报告或降级模板。
            rejected={k for r in change["retrieval"] for k in r["rejected"]}
            for key in ("knowledge_evidence","knowledge_sources"):
                change[key]=[h for h in change[key] if h["chunk_id"] not in rejected]
            if not change["knowledge_evidence"]:
                change["knowledge_status"]="insufficient_evidence"
        error=s["result"].get("error")
        batch=s["batch_errors"]+([error] if error else [])
        change.update(batch_errors=batch,current_task=s["current_task"],denied=error or "")
        change["evidence_seal"]=evidence_seal({**s,**change})
        return go("validate_evidence",**change)

    def validate_evidence(self,s):
        change=evidence_validator.validate(s)
        data={**s,**change}
        if not s["rule_path"]:
            self.dialogue.feedback(data,s["current_task"],s["denied"])
        if active.get() and active.get().stop:
            reason=active.get().stop
            return go("local_report",**{**change,"requires_human_review":True},
                      stop_reason="no_progress" if reason in {"repeat","periodic"} else reason)
        if s["pending_tasks"] and not (s["rule_path"] and s["errors"]):
            return go("check_budget",**change)
        if s["rule_path"]:
            decision=router.decide(data,self.config)
            if decision.get("pending_tasks"):
                return go("check_budget",**change,**decision)
            return self.finish_evidence(data,change,decision["stop_reason"])
        if s["no_progress"]>=self.llm.max_no_progress:
            return go("local_report",**change,stop_reason="no_progress")
        if self.tracker.remaining()["llm"]<=1:
            return self.finish_evidence(data,change)
        return go("llm_decide",**change,routing_reason="回传每个调用的证据摘要或错误")

    def finish_evidence(self,s,change=None,reason=None):
        change=dict(change or {})
        if s["errors"]:
            error=s["errors"][-1]["code"]
            reason=error if error in ("event_not_found","sensor_not_found") else "tool_error"
        if not s["rule_path"] and not reason:
            req=evidence_requirements(s)
            if s["batch_errors"] and not (evidence(s) or s["retrieval"]):
                return go("local_report",stop_reason="tool_error",requires_human_review=True,
                          errors=[dict(tool="restricted",code=s["batch_errors"][-1])],
                          evidence_status="insufficient_evidence")
            if req["missing_evidence"] or req["missing_search"] or not (evidence(s) or s["retrieval"]):
                return {**change,**self.fallback(s,"incomplete_evidence")}
            reason=("model_conflict" if s["model_conflict"] else
                    "completed" if s["evidence_status"]=="sufficient" else "insufficient_evidence")
        local=s["fallback_reasons"] or s["errors"] or not (evidence(s) or knowledge(s))
        return go("local_report" if local else "llm_generate_report",**change,stop_reason=reason)

    def llm_generate_report(self,s):
        try:
            self.dialogue.report(s)
        except ValidationError as error:
            return self.invalid_answer(s,error)
        except LLMError as error:
            if error.code!="invalid_response":
                raise
            return self.invalid_answer(s,ValidationError(error.code,"response","report","invalid_envelope"))
        return go("validate_answer",routing_reason="结构化报告待核对")

    def _validation(self,s,error=None,regenerate=False):
        # 目录编译在发送报告请求之前进行。不能把本地失败记到上一条计划或决策请求上。
        latest=self.tracker.calls[-1] if self.tracker.calls else {}
        index=latest.get("llm_call_index") if latest.get("stage")=="report" else None
        row=validation_record(s,index,error,regenerate=regenerate)
        if self.llm.debug_validation:
            detail=diagnostics(s,self.dialogue.candidate,error)
            row["diagnostics"]=detail
            self._previews.append(dict(llm_call_index=index,**detail,**debug_view(s,self.dialogue.candidate)))
        return s["validation_records"]+[row]

    def invalid_answer(self,s,error):
        errors=s["answer_errors"]+[error.issue["code"]]
        if error.issue["rule"] in {"catalog_mismatch","catalog_unavailable"}:
            # 正式库不可核对时模型重选无法修复。保留原工具历史，规则渲染也不能使用这批材料。
            return dict(self.fallback(s,error.issue["rule"]),next_node="local_report",answer_errors=errors,
                        validation_records=self._validation(s,error),knowledge_sources=[],knowledge_evidence=[],
                        knowledge_status="insufficient_evidence",requires_human_review=True,
                        evidence_status="conflicting_evidence" if s["model_conflict"] else "insufficient_evidence",
                        reasons=s["reasons"]+["知识来源未能与本地审核库核对，已隔离，需人工复核。"])
        remaining=self.tracker.remaining()
        regenerate=(len(errors)<2 and all(remaining[k]>0 for k in ("llm","seconds","input","output","total"))
                    and s["current_step"]+1<s["max_steps"]-2)
        records=self._validation(s,error,regenerate)
        if regenerate:
            return go("llm_generate_report",answer_errors=errors,validation_records=records,
                      routing_reason="按失败字段重新生成一次")
        # 保持原有汇总降级码，逐请求记录提供实际原因。
        return dict(self.fallback(s,"invalid_answer"),answer_errors=errors,validation_records=records)

    def validate_answer(self,s):
        draft=self.dialogue.candidate
        try:
            if s["report_mode"]=="structured":
                answer,refs,choices=validate_selection(s,draft,sent=self.dialogue.sent_options)
            else:
                validate_answer(s,draft)
                answer,refs=render(s,draft),draft["citations"]
                choices=dict(selected_event_evidence=[k for k in refs if k.startswith("E")],
                             knowledge_refs=[k for k in refs if k.startswith("K")])
        except ValidationError as error:
            return self.invalid_answer(s,error)
        sources={"E0":"fusion","E1":"offline","E2":"evaluation","E3":"warnings","E4":"fusion",
                 "E5":"errors","E6":"gaps","E7":"dictionary"}
        sources.update({key:v["chunk_id"] for key,v in knowledge(s).items()})
        return go("finalize",generation=self.client.provider,final_answer=answer,
                  report_provenance=dict(decision_source=self.client.provider,facts_source="local_evidence",
                                         advice_source=("local_catalog" if s["report_mode"]=="structured"
                                                        else self.client.provider),**choices),
                  validation_records=self._validation(s),
                  citations={key:sources[key] for key in refs},routing_reason="事实和引用校验通过")

    def fallback(self,s,reason):
        # 已有证据时只降级报告，避免重复执行整个任务。规划阶段失败可改用 4A 工具计划。
        changes=dict(rule_path=True,fallback_reasons=s["fallback_reasons"]+[reason],
                     routing_reason="降级为本地规则执行")
        if not s["tool_history"] and reason!="time_budget" and s["intent"]!="unknown":
            return go("rule_plan",**changes)
        stop=s["stop_reason"] or ("model_conflict" if s["model_conflict"] else reason)
        req=evidence_requirements(s)
        if reason=="incomplete_evidence" or req["missing_evidence"] or req["missing_search"]:
            changes.update(evidence_status="conflicting_evidence" if s["model_conflict"] else "insufficient_evidence",
                           requires_human_review=True,
                           reasons=s["reasons"]+["缺少必要的事件、测点或知识证据，不能完成复核"])
        return go("local_report",**changes,stop_reason=stop)

    def local_report(self,s):
        reasons=s["fallback_reasons"]
        if not reasons and s["stop_reason"] in {"no_progress","time_budget","tool_error","step_budget",
                                                  "tool_budget","supplement_budget","tool_timeout","cancelled",
                                                  "consecutive_errors","circuit_open"}:
            reasons=[s["stop_reason"]]
        return go("finalize",final_answer=self.generator.generate(s),generation="rule",fallback_reasons=reasons,
                  report_provenance=dict(decision_source="rule",facts_source="local_evidence",
                                         advice_source="rule",fallback=bool(reasons)))

    def finalize(self,s):
        values=finalize(s)
        usage=self.tracker.summary()
        usage.update(tool_calls=s["stats"]["tool_calls"],rag_calls=s["stats"]["rag_calls"],
                     reranks=s["stats"]["reranks"],
                     retrieval_latency_ms=sum(r.get("retrieval_latency_ms") or 0 for r in s["retrieval"]
                                              if not r.get("cache_hit")),
                     remaining_llm_calls=self.tracker.remaining()["llm"],
                     decision_repairs=sum(t["stage"]=="decision_repair" for t in self.tracker.calls),
                     total_latency_ms=values["latency_ms"],fallbacks=len(s["fallback_reasons"]),
                     regenerations=max(0,sum(t["stage"]=="report" and t["attempt"]==1
                                              for t in self.tracker.calls)-1))
        usage.update(tool_latency_ms=sum(t["execution_time_ms"] for t in s["tool_history"]),
                     llm_latency_ms=sum(c["latency_ms"] for c in self.tracker.calls))
        passed=bool(s["validation_records"] and s["validation_records"][-1]["validation_passed"])
        failed=bool(s["fallback_reasons"])
        origin=dict(s["report_provenance"],provider=self.client.provider,generation=s["generation"],
                    report_mode=s["report_mode"],validation_passed=passed,
                    knowledge_source=("approved_local_kb" if any(k.startswith("K") for k in s["citations"])
                                      else "rule" if s["generation"]=="rule" and knowledge(s) else "none"),
                    fallback=failed,fallback_reason=s["fallback_reasons"][-1] if failed else None,
                    regenerations=usage["regenerations"])
        values.update(usage=usage,dry_run=self.tracker.preview,report_provenance=origin)
        return go(END,**values)

    def _tracked_llm(self,name):
        def node(s:LLMState):
            start=perf_counter()
            before=len(self.tracker.calls) if name!="parse_request" else 0
            try:
                if name not in ("parse_request","local_report","finalize") and not self.tracker.remaining()["seconds"]:
                    raise LLMError("time_budget")
                if active.get():active.get().steps=max(active.get().steps,s["current_step"])
                if active.get() and name not in ("parse_request","local_report","finalize"):
                    active.get().check()
                change=getattr(self,name)(s)
            except Fault as exc:
                change=go("local_report",stop_reason=exc.code,requires_human_review=True,fallback_reasons=[exc.code])
            except LLMError as exc:
                change=self.fallback(s,exc.code)
            step=s["current_step"]+1
            if step>=s["max_steps"]-2 and change["next_node"] not in ("local_report","finalize",END):
                change.update(next_node="local_report",stop_reason="step_budget",requires_human_review=True)
            data={**s,**change,"current_step":step}
            tool=data["tool_history"][-1] if name=="execute_tools" and change.get("tool_history") else {}
            if tool and "remaining" in tool:
                rem=self.tracker.remaining()
                rem["seconds"]=min(rem["seconds"],tool["remaining"]["seconds"])
                tool["remaining"].update(rem)
            row=record(data,name,(perf_counter()-start)*1000,tool)
            row.update(llm_calls=self.tracker.calls[before:],fallbacks=data["fallback_reasons"],
                       answer_errors=data["answer_errors"],mode=self.mode,provider=self.client.provider,
                       tool_call_id=tool.get("tool_call_id"))
            if change.get("validation_records"):
                row["validation"]=change["validation_records"][-1]
            if name in ("llm_decide","repair_decision") and self.tracker.calls[before:]:
                # 在图步数检查之后记录实际路由。原始消息和调试预览不写入状态与 JSONL。
                call=self.tracker.calls[-1]
                d=self.dialogue.last_decision
                item=dict(run_id=s["run_id"],llm_call_index=call["llm_call_index"],stage=call["stage"],
                          finish_reason=call["finish_reason"],tool_call_count=call["tool_call_count"],
                          response_kind=d.kind if d else "request_error",action=d.action if d else None,
                          error_code=(d.error if d else None) or call["error_code"] or
                                     (change["fallback_reasons"][-1] if change.get("fallback_reasons") else None),
                          rule=d.rule if d else None,json_offset=d.offset if d else None,
                          routing_reason=data["routing_reason"],next_node=change["next_node"],
                          remaining_llm_calls=self.tracker.remaining()["llm"],
                          feedback_pairs=self.dialogue.sent_pairs,requirements=evidence_requirements(s))
                change["decision_records"]=s["decision_records"]+[item]
                row["decision"]=item
                if self.llm.debug_decision:
                    self._decision_previews.append(dict(item,**self.dialogue.last_preview))
            if name=="llm_generate_report" and self.tracker.calls[before:]:
                row["feedback_pairs"]=self.dialogue.sent_pairs
            if name=="finalize":
                row["usage"]=data["usage"]
                row["report_mode"]=data["report_mode"]
                row["report_provenance"]=data["report_provenance"]
            return {**change,"current_step":step,"trace":s["trace"]+[row]}
        return node

    def _compile(self):
        flow=StateGraph(LLMState)
        edges={"parse_request":["resolve_context"],"resolve_context":["build_llm_context"],
            "build_llm_context":["llm_plan","rule_plan"],"rule_plan":["check_budget"],
            "llm_plan":["llm_decide"],
            "llm_decide":["llm_plan","llm_decide","repair_decision","validate_tool_calls","llm_generate_report"],
            "repair_decision":["llm_plan","llm_decide","llm_generate_report"],
            "validate_tool_calls":["check_budget"],"check_budget":["execute_tools"],
            "execute_tools":["update_evidence"],"update_evidence":["validate_evidence"],
            "validate_evidence":["check_budget","llm_decide","llm_generate_report"],
            "llm_generate_report":["validate_answer","llm_generate_report"],
            "validate_answer":["llm_generate_report","finalize"],"local_report":["finalize"],"finalize":[END]}
        for name,targets in edges.items():
            flow.add_node(name,self._tracked_llm(name))
            if name not in ("local_report","finalize"):
                targets.append("local_report")
            if name in ("llm_plan","llm_decide","repair_decision","validate_tool_calls"):
                targets.append("rule_plan")
            flow.add_conditional_edges(name,lambda s:s["next_node"],{t:t for t in targets})
        flow.add_edge(START,"parse_request")
        return flow.compile(checkpointer=self.saver)
