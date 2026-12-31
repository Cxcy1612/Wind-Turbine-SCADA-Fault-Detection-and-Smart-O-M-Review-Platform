"""图边与检索路由分工。图决定下一次操作，底层检索仍自行选择 BM25、向量或重排。"""
from ..retrieval.router import MISSING
from ..retrieval.terms import analyze
from .config import AgentConfig
from .governance import active,REASONS,Limits
from .planner import task
from .state import AgentState
from .tool_registry import SEARCH


def select_tool(s: AgentState, config: AgentConfig) -> dict:
    job = s["pending_tasks"][0]
    if s["stats"]["tool_calls"] >= config.max_tool_calls:
        return dict(stop_reason="tool_budget",routing_reason="已达到调用上限")
    if job["supplement"] and s["stats"]["supplements"] >= config.max_supplements:
        return dict(stop_reason="supplement_budget",routing_reason="已达到补查上限")
    return dict(current_task=job,pending_tasks=s["pending_tasks"][1:],routing_reason=job["reason"])


def supplement(s: AgentState):
    """只为仍有检索空间的知识问题补查，缺手册或停机记录时不拿一般资料填补。"""
    q = s["user_query"]
    if s["intent"]!="knowledge_query" or MISSING.search(q):
        return None
    _, physical = analyze(q)
    if not physical:
        return None
    used = {t["tool"] for t in s["completed_tasks"]}
    if "search_sensor_knowledge" not in used:
        return task("search_sensor_knowledge",dict(query=q),"限定测点字典补查物理含义",True)
    if "search_knowledge_base" not in used:
        return task("search_knowledge_base",dict(query=q),"补查通用原理",True)
    return None


def stalled(s):
    ctrl=active.get()
    return s["no_progress"] >= (ctrl.limits if ctrl else Limits()).rule_stalled


def decide(s: AgentState, config: AgentConfig) -> dict:
    if active.get() and active.get().stop:
        reason=active.get().stop
        return dict(stop_reason="no_progress" if reason in {"repeat","periodic"} else reason,
                    routing_reason=REASONS[reason],requires_human_review=True)
    if stalled(s):
        return dict(stop_reason="no_progress",routing_reason="连续未获得新证据",requires_human_review=True)
    if s["errors"]:
        code = s["errors"][-1]["code"]
        return dict(stop_reason=code if code in {"event_not_found","sensor_not_found"} else "tool_error",
                    routing_reason="保留结构化错误和已取得的证据")
    if s["model_conflict"] and s["intent"]!="data_quality_query":
        return dict(stop_reason="model_conflict",routing_reason="保留原始冲突，停止补查")
    if s["evidence_status"]=="sufficient":
        return dict(stop_reason="completed",routing_reason="计划完成且有证据")
    job = supplement(s)
    if job:
        if s["stats"]["supplements"]>=config.max_supplements:
            return dict(stop_reason="supplement_budget",routing_reason="补查预算已用完")
        return dict(pending_tasks=[job],task_plan=s["task_plan"]+[job],routing_reason=job["reason"])
    return dict(stop_reason="insufficient_evidence",routing_reason="没有可补足缺口的未执行工具")


def dispatch(s: AgentState) -> str:
    if s["stop_reason"]:
        return "validate_evidence"
    return "retrieve_knowledge" if s["current_task"]["tool"] in SEARCH else "execute_tool"


def after_update(s: AgentState) -> str:
    if (active.get() and active.get().stop) or s["errors"] or not s["pending_tasks"] or stalled(s):
        return "validate_evidence"
    return "select_tool"
