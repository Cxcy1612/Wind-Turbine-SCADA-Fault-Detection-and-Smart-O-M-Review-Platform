"""LangGraph 的状态通道使用替换语义。每轮新建所有集合，仅 memory 由上轮传递。"""
from typing import TypedDict
from uuid import uuid4
from time import perf_counter

from .config import AgentConfig


class Task(TypedDict):
    tool: str
    args: dict
    reason: str
    supplement: bool


class AgentState(TypedDict, total=False):
    # 入口及指代解析
    session_id: str
    run_id: str
    user_query: str
    event_id: str | None
    farm_id: str | None
    asset_id: str | None
    sensor: str | None
    memory: dict
    explicit_event: bool
    intent: str
    clarification: str
    missing_event: bool
    # Planner、选择和执行
    task_plan: list[Task]
    pending_tasks: list[Task]
    completed_tasks: list[Task]
    current_task: dict
    current_step: int
    max_steps: int
    tool_history: list[dict]
    result: dict
    tool_cache: dict
    no_progress: int
    stats: dict
    # 证据和校验
    model_evidence: dict
    sensor_evidence: dict
    knowledge_evidence: list[dict]
    knowledge_sources: list[dict]
    retrieval: list[dict]
    time_gaps: list[dict]
    gap_source: str | None
    standstill_check: dict
    model_status: str | None
    knowledge_status: str
    evidence_status: str
    model_conflict: bool
    gap_risk: bool
    requires_human_review: bool
    reasons: list[str]
    # 决策、报告和追踪
    errors: list[dict]
    execution_status: str
    stop_reason: str
    routing_reason: str
    final_answer: str
    latency_ms: float
    started: float
    trace: list[dict]


def initial(query: str, event_id, session_id: str, config: AgentConfig) -> AgentState:
    """显式覆盖每一个任务字段，避免 Checkpointer 将上一轮工具结果并入新任务。"""
    return AgentState(session_id=session_id, run_id=uuid4().hex, user_query=query,
        event_id=str(event_id) if event_id is not None else None, farm_id=None, asset_id=None,
        sensor=None, explicit_event=event_id is not None, intent="unknown", clarification="", missing_event=False,
        task_plan=[], pending_tasks=[], completed_tasks=[], current_task={}, current_step=0,
        max_steps=config.max_steps, tool_history=[], result={}, tool_cache={}, no_progress=0,
        stats=dict(tool_calls=0, executions=0, duplicates=0, cache_hits=0, rag_calls=0,
                   reranks=0, supplements=0, valid_arguments=0),
        model_evidence={}, sensor_evidence={}, knowledge_evidence=[], knowledge_sources=[],
        retrieval=[], time_gaps=[], gap_source=None, standstill_check={}, model_status=None, knowledge_status="not_requested",
        evidence_status="insufficient_evidence", model_conflict=False, gap_risk=False,
        requires_human_review=False, reasons=[], errors=[], execution_status="running",
        stop_reason="", routing_reason="", final_answer="", latency_ms=0., started=perf_counter(), trace=[])
