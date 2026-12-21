"""保留 Phase 1 原始证据，检索材料只附加到独立字段。"""
import csv
from functools import lru_cache
from time import perf_counter
from wind_kb_phase2.bridge import event_summary, make_query
from ..paths import AUDIT
from ..tools import get_event_evidence
from ..retrieval.search import default_engine, SENSOR
from ..retrieval.bm25 import tokenize
from ..retrieval.router import route
from ..retrieval.evidence_gate import with_model


@lru_cache(maxsize=1)
def _gaps() -> dict:
    """只取审计表中的间断事实，不读取诊断或维修记录。"""
    table = {}
    path = AUDIT / "time_gaps.csv"
    if path.exists():
        with path.open(encoding="utf-8-sig", newline="") as f:
            for row in csv.DictReader(f):
                table.setdefault(row["event_id"], []).append({
                    "previous_time": row["previous_time"], "next_time": row["next_time"],
                    "missing_grid_steps": int(row["missing_grid_steps"]),
                    "inside_interval": row["inside_interval"] == "True"})
    return table


def event_gaps(event_id: str) -> list[dict]:
    """只读审计间断事实，供上下文构建器和工作流共享。"""
    return [dict(row) for row in _gaps().get(str(event_id), [])]


def retrieval_query(question: str, summary: dict, mode: str) -> str:
    """输入已取得的证据摘要，只负责组装查询，不再读取模型或执行检索。"""
    query = question.strip() if SENSOR.search(question) else make_query(question, summary)
    if mode == "auto" and question.strip():
        if route(question).query_type != "multi_source":
            query = question.strip()
        else:
            query += " 模型告警 异常检测 重构误差"
    return query


def build_context(event_id: int, question: str = "", top_k: int = 5, *,
                  as_of: str | None = None, mode: str = "bm25", threshold: float = -1,
                  recall_k: int = 20, rrf_k: int = 60, rerank: bool = False,
                  device: str = "auto", **options) -> dict:
    """生成可序列化的事后上下文。完整事件证据包含未来信息，拒绝在线调用。"""
    if as_of is not None:
        raise ValueError("完整 Phase 1 证据只允许事后复核")
    evidence = get_event_evidence(event_id)
    if "error" in evidence:
        raise ValueError("事件读取失败 " + evidence["error"]["code"])
    # 复用原包的白名单和前三个测点，无需重复读取事件。
    summary = event_summary(event_id, fetch=lambda _: evidence)
    # 用户明确问某个编号时，不把其他高误差测点附加到检索词。
    query = retrieval_query(question, summary, mode)
    trace = {}
    engine = default_engine()
    start = perf_counter()
    hits = engine.search(query, top_k, farm_id=evidence["farm_id"], asset_id=evidence["asset_id"],
                         mode=mode, threshold=threshold, recall_k=recall_k, rrf_k=rrf_k,
                         rerank=rerank, device=device, trace=trace, event=evidence,
                         original=question.strip(), **options)
    trace["total_ms"] = (perf_counter() - start) * 1000
    gaps = event_gaps(evidence["event_id"])
    gate = with_model(trace["evidence_gate"], evidence, gaps, question)
    notes = ["仅限事后复核。资料命中和重构误差不能单独确认故障根因。"]
    if gaps:
        notes.append("时间间断只表示未覆盖的采样时点，不能证明设备停机。未插值，需核对运行状态等独立证据。")
    if not evidence["early_warning"]["evidence_available"]:
        notes.append("未取得可用的提前预警证据。")
    if not summary["sensors"]:
        notes.append("没有预警期测点排名，未补造测点或从事件后取值。")
    if not hits:
        notes.append("缺少匹配资料，无法提供知识引用。")
    if summary["status"] == "review_required":
        notes.append("保留原人工复核要求，需进一步核对独立证据。")
    return {
        "mode": "retrospective_only", "user_question": question,
        "retrieval": trace, "time_gaps": list(gaps), "evidence_gate": gate,
        "gap_source": "reports/CARE_v1_Wind_Farm_C/time_gaps.csv" if gaps else None,
        "event_evidence": evidence, "retrieval_query": query,
        "keywords": list(dict.fromkeys(tokenize(query))),
        "knowledge": hits,
        "knowledge_sources": [{k: hit[k] for k in ("chunk_id", "source", "source_url", "section")}
                              for hit in hits],
        "limitations": notes,
    }
