"""固定离线工作流。Web 调用方不能提供模型、提示词、轨迹、工具参数或检索策略。"""
from collections import OrderedDict
import hashlib
import re
from threading import Lock
from ..agent.turns import Turns
import unicodedata
from uuid import uuid4

from ..agent.config import AgentConfig
from ..agent.memory import parse_request
from ..llm.context import INJECTION, sensitive
from .catalog import SOURCES

MODE = dict(mode="llm_agent", provider="mock", report_mode="structured", retrieval_mode="bm25")
PRIVATE_PATH = re.compile(r"[/\\]|\b(?:outputs|reports|src|data|knowledge_base)\b.*\.(csv|jsonl?|py)\b", re.I)


class InvalidQuestion(ValueError):
    pass


def validate_query(event_id: int, query: str):
    q = unicodedata.normalize("NFKC", query)
    if sensitive(q) or INJECTION.search(q) or PRIVATE_PATH.search(q):
        raise InvalidQuestion
    # 与 CLI 共用事件号识别。多事件请求在进入 LangGraph 之前拒绝，不写入任何会话。
    if parse_request({"event_id": str(event_id), "user_query": q}).get("clarification"):
        raise InvalidQuestion
    for match in re.finditer(r"(?:event|事件)(?:\s*id|编号|号)?\s*[:#_-]?\s*([0-9]+)(\.[0-9]+)?", q, re.I):
        if match[2] or int(match[1]) != event_id:
            raise InvalidQuestion


def _workflow():
    from ..agent.llm_graph import build_workflow
    from ..llm.config import LLMConfig
    return build_workflow(MODE["mode"], config=AgentConfig(retrieval_mode=MODE["retrieval_mode"], log_dir=None),
                          llm=LLMConfig(provider=MODE["provider"], report_mode=MODE["report_mode"],
                                        allow_remote=False))


def _report(state, event):
    """只投影通过本轮校验的 Structured 报告。拒绝、降级与澄清不回显原问题或模型草稿。"""
    model = state["model_evidence"]
    if str(state.get("event_id")) != str(event["event_id"]) or (model and (
            str(model.get("event_id")) != str(event["event_id"])
            or model.get("farm_id") != event["farm_id"] or model.get("asset_id") != event["asset_id"]
            or model.get("analysis_window") != event["analysis_window"])):
        raise InvalidQuestion
    if state.get("model_status") and state["model_status"] != event["fusion_status"]:
        raise InvalidQuestion
    if state["execution_status"] in {"refused", "needs_input"}:
        raise InvalidQuestion
    ok = (state["execution_status"] == "completed" and state["provider"] == "mock"
          and state["generation"] == "mock" and state["report_mode"] == "structured"
          and state["report_provenance"].get("validation_passed") is True
          and state["validation_records"] and state["validation_records"][-1]["validation_passed"] is True)
    answer = state["final_answer"]
    # sensitive 是输入过滤器，也会命中本地固定的否定性提示“无法确认维修结论”。
    # 只在二次泄漏扫描时跳过这句受控说明，原始校验结果与交付正文保持逐字一致。
    scan = answer.replace("证据不足，不能确认具体参数、设备状态或维修结论。", "")
    # 只排除合法的物理单位，避免把风速单位里的斜杠误当成文件路径。
    scan = re.sub(r"(?<![\w/])(?:m/s|km/h|W/m²)(?![\w/])", "", scan)
    if not ok or not answer or sensitive(scan) or PRIVATE_PATH.search(scan):
        raise RuntimeError("unavailable_report")
    refs = {}
    approved = {h["chunk_id"] for h in state["knowledge_evidence"]}
    for key, source in state["citations"].items():
        if key in SOURCES:
            refs[key] = SOURCES[key]
        elif (re.fullmatch(r"K[1-9]\d*", key) and source in approved and
              re.fullmatch(r"[\w.#:-]{1,140}", source) and not sensitive(source)):
            refs[key] = source
        else:
            raise RuntimeError("unavailable_citation")
    return dict(answer=answer, citations=refs, generation="mock", validation_passed=True,
                requires_human_review=state["requires_human_review"], evidence_status=state["evidence_status"])


class Sessions:
    """单进程复用图。每个浏览器会话仅保留一个活动事件，换事件、异常或超限即清除检查点。"""
    def __init__(self, capacity=64):
        self.capacity = capacity
        self.active = OrderedDict()
        self.flow = None
        self.lock = Lock()
        self.turns = Turns(self.lock)

    def reply(self, event, query, session_id):
        key = hashlib.sha256(session_id.encode()).hexdigest()
        event_id = event["event_id"]
        with self.turns.enter(key):
            with self.lock:
                if self.flow is None:
                    self.flow = _workflow()
                # 正在处理的会话先取出，不能在另一会话触发容量回收时删除它。
                previous = self.active.pop(key, None)
            if previous and previous[0] == event_id:
                sid = previous[1]
            else:
                if previous:
                    self.flow.saver.delete_thread(previous[1])
                sid = uuid4().hex
            try:
                state = self.flow.run(query, event_id, sid)
                result = _report(state, event)
            except Exception:
                self.flow.saver.delete_thread(sid)
                raise
            with self.lock:
                self.active[key] = (event_id, sid)
                if len(self.active) > self.capacity:
                    _, (_, oldest) = self.active.popitem(last=False)
                    self.flow.saver.delete_thread(oldest)
            return result
