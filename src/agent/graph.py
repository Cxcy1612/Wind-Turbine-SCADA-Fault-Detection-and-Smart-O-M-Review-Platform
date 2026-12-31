"""基于真实 LangGraph StateGraph 的单轮执行图。条件边决定继续取证、停止或请求澄清。"""
from threading import RLock
from .turns import Turns
from .governance import turn,entered_at,active,REASONS,Fault
from time import perf_counter
from uuid import uuid4

from langgraph.checkpoint.memory import InMemorySaver
from langgraph.graph import END, START, StateGraph
from langsmith import tracing_context

from . import evidence_validator, memory, planner, router
from .config import AgentConfig
from .executor import execute
from .report_generator import ChineseReport, ReportGenerator
from .state import AgentState, initial
from .tool_registry import registry
from .tracing import record, write_trace


def finalize(s: AgentState) -> dict:
    reason = s["stop_reason"]
    status = {"missing_context":"needs_input","out_of_domain":"refused","tool_error":"failed",
              "event_not_found":"not_found","sensor_not_found":"not_found","consecutive_errors":"failed",
              "tool_timeout":"failed","cancelled":"cancelled","no_progress":"partial"}.get(reason,"completed")
    if reason.endswith("budget"):
        status = "budget_exhausted"
    return dict(memory=memory.remember(s),execution_status=status,latency_ms=(perf_counter()-s["started"])*1000,
                result={},tool_cache={},current_task={},routing_reason="结束本轮并保存已确认实体")


class Workflow:
    """每个实例复用图。同一 thread 串行读写检查点，不同 thread 可并行。"""
    def __init__(self, config: AgentConfig | None=None, generator: ReportGenerator | None=None):
        self.config = config or AgentConfig()
        self.generator = generator or ChineseReport()
        self.specs = registry()
        self.saver = InMemorySaver()
        self.lock = RLock()
        self.turns = Turns(self.lock)
        self.graph = self._compile()

    def _tracked(self, name, fn):
        def run_node(state: AgentState) -> dict:
            start = perf_counter()
            ctrl=active.get()
            try:
                if ctrl:ctrl.steps=max(ctrl.steps,state["current_step"])
                if ctrl and name not in ("generate_report","finalize"):
                    ctrl.check()
                change = fn(state)
            except Fault as exc:
                change=dict(stop_reason=exc.code,requires_human_review=True,evidence_status="insufficient_evidence",
                            routing_reason=REASONS.get(exc.code,"工具执行中止"))
            change["current_step"] = state["current_step"]+1
            terminal = name in {"create_plan","decide_next_action"} and change.get("stop_reason")
            if (name not in {"finalize","generate_report"} and not terminal and
                    change["current_step"] >= state["max_steps"]-2):
                if "fusion_result" in change.get("model_evidence",state["model_evidence"]):
                    change.update(evidence_validator.validate({**state,**change}))
                change.update(stop_reason="step_budget",routing_reason="预留报告与结束节点",
                              evidence_status="insufficient_evidence",requires_human_review=True)
            data = {**state,**change}
            tool = data["tool_history"][-1] if name in {"execute_tool","retrieve_knowledge"} and data["tool_history"] else {}
            change["trace"] = state["trace"]+[record(data,name,(perf_counter()-start)*1000,tool)]
            return change
        return run_node

    def _compile(self):
        flow = StateGraph(AgentState)
        def invoke(s):
            return execute(s,self.specs,self.config)

        nodes = dict(parse_request=memory.parse_request,resolve_context=memory.resolve_context,
            classify_intent=lambda s:dict(intent=planner.classify(s)),
            create_plan=planner.plan,select_tool=lambda s:router.select_tool(s,self.config),
            execute_tool=invoke,retrieve_knowledge=invoke,update_evidence=evidence_validator.update_evidence,
            validate_evidence=evidence_validator.validate,
            decide_next_action=lambda s:router.decide(s,self.config),
            generate_report=lambda s:dict(final_answer=self.generator.generate(s)),
            finalize=finalize)
        for key,fn in nodes.items():
            flow.add_node(key,self._tracked(key,fn))
        flow.add_edge(START,"parse_request")

        def connect(source, destinations, choose=None):
            # 每条业务边统一受图步数限制，避免在工具循环内部耗尽 LangGraph 递归上限。
            def next_node(s):
                if s["stop_reason"] in {"step_budget","time_budget","cancelled","tool_timeout"}:
                    return "generate_report"
                return choose(s) if choose else destinations[0]
            options = list(dict.fromkeys([*destinations,"generate_report"]))
            flow.add_conditional_edges(source,next_node,{dest:dest for dest in options})

        connect("parse_request",["resolve_context"])
        connect("resolve_context",["classify_intent"])
        connect("classify_intent",["create_plan"])
        connect("create_plan",["select_tool"],lambda s:"generate_report" if s["stop_reason"] else "select_tool")
        connect("select_tool",["execute_tool","retrieve_knowledge","validate_evidence"],router.dispatch)
        for key in ("execute_tool","retrieve_knowledge"):
            connect(key,["update_evidence"])
        connect("update_evidence",["validate_evidence","select_tool"],router.after_update)
        connect("validate_evidence",["decide_next_action"],
                lambda s:"generate_report" if s["stop_reason"] else "decide_next_action")
        connect("decide_next_action",["select_tool"],
                lambda s:"generate_report" if s["stop_reason"] else "select_tool")
        flow.add_edge("generate_report","finalize")
        flow.add_edge("finalize",END)
        return flow.compile(checkpointer=self.saver)

    def run(self, query: str, event_id: int | str | None=None, session_id: str | None=None, *, cancel=None) -> AgentState:
        if not isinstance(query,str) or len(query)>1800:
            raise ValueError("问题必须为不超过 1800 字符的文本")
        sid = session_id if session_id is not None else uuid4().hex
        if not isinstance(sid,str) or not sid.strip() or len(sid)>128:
            raise ValueError("会话编号无效")
        cfg = {"configurable":{"thread_id":sid},"recursion_limit":self.config.max_steps+5}
        entered = entered_at.get() or perf_counter()
        with turn(self.config,entered,getattr(self,"llm",None),cancel) as ctrl, self.turns.enter(sid,ctrl) as wait_ms, tracing_context(enabled=False):
            request = initial(query,event_id,sid,self.config)
            request["started"]=entered
            ctrl.scope={"session":sid,"run":request["run_id"]}
            request["max_steps"]=min(request["max_steps"],ctrl.limits.steps)
            ctrl.queue_ms=wait_ms
            # 从实际图检查点读取上一轮确认的指代，随后释放旧执行轨迹，避免累积上一轮证据。
            prior = self.graph.get_state(cfg).values
            if prior:
                request["memory"] = prior.get("memory",{})
                self.saver.delete_thread(sid)
            result = self.graph.invoke(request,config=cfg)
            result["latency_ms"] = (perf_counter()-entered)*1000
            result["trace"][-1]["queue_ms"] = wait_ms
            result["trace"][-1]["total_ms"] = result["latency_ms"]
            if self.config.log_dir is not None:
                write_trace(self.config.log_dir,result["run_id"],result["trace"])
            for internal in ("started","tool_cache","result","current_task"):
                result.pop(internal,None)
            return result

    def mermaid(self) -> str:
        """直接导出编译后的执行图，不请求在线绘图服务。"""
        return self.graph.get_graph().draw_mermaid()
