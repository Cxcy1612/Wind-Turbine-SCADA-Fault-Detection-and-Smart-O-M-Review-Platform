"""先按用途、事件和可用时间筛选，再建立本次查询的 BM25 统计量。"""
import re
from contextvars import ContextVar
from time import perf_counter
from dataclasses import fields
from functools import lru_cache

from ..knowledge.knowledge_repository import KnowledgeRepository
from ..knowledge.schemas import Chunk, normalize_id, parse_time
from .bm25 import BM25

from .router import SENSOR, route, sensor_ids, weights
from .terms import analyze, compatible
from .inference_cache import InferenceCache
from .evidence_gate import check_knowledge, in_scope
FILTERS = {f.name for f in fields(Chunk)} - {"content", "keywords", "interpretation"}
# 工作流内部可临时绑定经 Phase 1 校验的快照。公开历史检索接口不接受调用方伪造的边界。
_verified_history = ContextVar("verified_history", default=None)


def allowed_time(chunk: Chunk, cutoff: str, *, live: bool) -> bool:
    """时区基准不同不能证明先后关系，按不可用处理。"""
    if live and (chunk.scope != "time_verified" or not chunk.available_at):
        return False
    end = parse_time(cutoff)
    try:
        if chunk.timestamp and parse_time(chunk.timestamp) >= end:
            return False
        if chunk.available_at and parse_time(chunk.available_at) > end:
            return False
    except TypeError:
        return False
    return True


class SearchEngine:
    def __init__(self, repository: KnowledgeRepository):
        self.repository = repository
        self.cache = InferenceCache()

    def search(self, query: str, top_k: int = 5, *, filters: dict | None = None,
               include_cases: bool = False, as_of: str | None = None,
               history_for: dict | None = None, farm_id: str | None = None,
               asset_id: str | None = None, mode: str = "bm25", threshold: float = -1.0,
               recall_k: int = 20, rrf_k: int = 60, rerank: bool = False,
               device: str = "auto", trace: dict | None = None, fusion: str | None = None,
               w_bm25: float = 1., w_dense: float = 1.5, protect: int = 1,
               rerank_limit: int | None = None, expand: bool | None = None,
               allow_rerank: bool = True, use_cache: bool = True, min_cosine: float = .55,
               event: dict | None = None, original: str | None = None) -> list[dict]:
        """as_of 一经指定，只允许已验证时间的材料。history_for 只能查询隔离案例。"""
        if type(top_k) is not int or not 1 <= top_k <= 50:
            raise ValueError("top_k 必须在 1 至 50 之间")
        started = perf_counter()
        if rerank and mode not in {"hybrid", "auto", "hybrid_rerank"}:
            raise ValueError("重排只支持混合检索")
        if type(recall_k) is not int or not 1 <= recall_k <= 50 or not -1 <= threshold <= 1:
            raise ValueError("候选数量或相似度阈值无效")
        query = query.strip() if isinstance(query, str) else ""
        question = original or query
        auto = mode == "auto"
        decision = route(question, "hybrid_rerank" if mode == "hybrid" and rerank else mode, allow_rerank)
        strategy = decision.selected_strategy
        kind = decision.query_type
        rerank = strategy == "hybrid_rerank"
        fusion = fusion or ("dynamic" if auto else "standard")
        if fusion not in {"standard", "weighted", "dynamic"} or not -1 <= min_cosine <= 1:
            raise ValueError("融合策略或证据阈值无效")
        if fusion == "standard":
            w_bm25, w_dense = 1., 1.
        elif fusion == "dynamic":
            w_bm25, w_dense = weights(kind)
        if auto and rerank_limit is None:
            rerank_limit = 10
        expand = auto if expand is None else expand
        rewritten, physical = analyze(question)
        if expand and strategy != "exact":
            query = query.replace(question, rewritten, 1)
        if trace is None:
            trace = {}
        trace.clear()
        trace.update(mode=mode, query_type=kind, selected_strategy=strategy, routing_reason=decision.routing_reason,
                     original_query=question, rewritten_query=query, rerank=rerank, reranker_enabled=False,
                     top_k=top_k, recall_k=recall_k, rrf_k=rrf_k, threshold=threshold,
                     fusion=fusion, w_bm25=w_bm25, w_dense=w_dense, protect=protect, rerank_limit=rerank_limit,
                     cache={}, eligible=0, candidate_count=0, stages={})
        mode = "hybrid" if rerank else strategy
        cache = self.cache if use_cache else None
        if auto and kind == "historical":
            history_for = history_for or event
            farm_id = asset_id = None
        scope = history_for or event
        candidates = []

        def finish(rows):
            hits = rows[:top_k]
            for h in hits:
                h.pop("text", None)
            gate = check_knowledge(question, hits, kind, {h["chunk_id"] for h in candidates},
                                   event=scope, as_of=as_of, min_cosine=min_cosine)
            trace.update(evidence_gate=gate, retrieval_latency_ms=(perf_counter()-started)*1000)
            # 显式基线保留未经门控的排名，便于复现实验。auto 仅返回允许引用的片段。
            return [h for h in hits if not auto or h["chunk_id"] in gate["accepted_evidence"]]

        if not query or mode == "abstain" or (auto and kind == "historical" and not history_for):
            return finish([])
        if as_of is not None:
            parse_time(as_of)
        filters = dict(filters or {})
        if set(filters) - FILTERS:
            raise ValueError("未知元数据字段")
        for key in ("farm_id", "asset_id", "event_id"):
            if filters.get(key) is not None:
                filters[key] = normalize_id(filters[key])
        ids = sensor_ids(query)
        # 自然语言中的显式编号也限定到指定测点。扩展查询含多个编号时仍允许通用知识。
        only_id = SENSOR.fullmatch(query.strip()) or (
            len(ids) == 1 and re.fullmatch(r"(?i)(?:请问\s*)?(?:sensor|power|wind_speed|reactive_power)_\d+"
                                          r"(?:_(?:avg|std|min|max))?\s*(?:是什么|什么意思|的含义)[?？。\s]*", query.strip()))
        for c in self.repository.chunks:
            if any(getattr(c, k) != v for k, v in filters.items()):
                continue
            if farm_id is not None and c.farm_id not in (None, farm_id):
                continue
            if asset_id is not None and c.asset_id not in (None, asset_id):
                continue
            if as_of is not None and not allowed_time(c, as_of, live=True):
                continue
            if history_for is not None:
                # 历史案例限同场其他机组，且发生时间必须早于本次事件。
                if (c.source_type != "historical_case"
                        or normalize_id(c.event_id) == normalize_id(history_for["event_id"])
                        or normalize_id(c.asset_id) == normalize_id(history_for["asset_id"])
                        or c.farm_id != history_for["farm_id"]
                        or not allowed_time(c, history_for["analysis_window"]["start"], live=False)):
                    continue
            elif c.source_type == "historical_case":
                continue
            if c.source_type == "literature_case" and not include_cases:
                continue
            if mode == "exact" and (c.source_type != "sensor" or c.sensor_id not in ids):
                continue
            if expand and c.source_type == "sensor" and not compatible(c.sensor_id, physical):
                continue
            if ids and c.source_type == "sensor" and c.sensor_id not in ids:
                continue
            if only_id and c.sensor_id not in ids:
                continue
            card = c.as_card()
            if not scope or in_scope(card, scope, as_of):
                candidates.append(card)
        if not candidates:
            return finish([])
        if trace is not None:
            trace["eligible"] = len(candidates)
        # 在两路召回前完成相同的审核、时间、机组和事件过滤。
        depth = recall_k if mode == "hybrid" else top_k
        def log_stage(name, rows, since):
            if trace is not None:
                trace["stages"][name] = {
                    "ms": (perf_counter() - since) * 1000,
                    "results": [dict(rank=i, **{k: v for k, v in hit.items() if k in {
                        "chunk_id", "doc_id", "source", "source_url", "section", "source_type", "score",
                        "bm25_rank", "bm25_score", "dense_rank", "dense_score", "rrf_rank",
                        "rrf_score", "rerank_rank", "rerank_score", "rank_gain", "rerank_ms"}})
                        for i, hit in enumerate(rows, 1)]}

        if mode == "exact":
            start = perf_counter()
            results = [dict(c, score=1.) for c in sorted(candidates, key=lambda c: c["chunk_id"])]
            log_stage("exact", results, start)
        if mode in {"bm25", "hybrid"}:
            start = perf_counter()
            sparse = BM25(candidates).search(query, depth)
            log_stage("bm25", sparse, start)
            results = sparse
        if mode in {"dense", "hybrid"}:
            from .vector_search import dense_index
            start = perf_counter()
            index = dense_index(self.repository.chunks, device)
            dense = index.search(query, candidates, depth, threshold, cache, trace["cache"])
            for hit in dense:
                hit["dense_score"] = hit["score"]
            log_stage("dense", dense, start)
            results = dense
        if mode == "hybrid":
            from .hybrid_search import weighted_rrf, protected_pool
            start = perf_counter()
            results = weighted_rrf(sparse, dense, rrf_k, w_bm25, w_dense)
            log_stage("rrf", results, start)
            if rerank and results:
                from .reranker import reranker, rerank_hits
                start = perf_counter()
                pool = protected_pool(results, rerank_limit, protect)
                trace.update(reranker_enabled=True, rerank_pool=[h["chunk_id"] for h in pool])
                prompt = question if auto else query
                if auto and kind == "multi_source" and scope:
                    prompt += " 异常检测 模型预警 重构误差"
                trace["rerank_query"] = prompt
                results = rerank_hits(prompt, pool, reranker(device), cache, trace["cache"])
                log_stage("reranker", results, start)
        trace["candidate_count"] = len(trace["stages"].get("rrf", {}).get("results", results))
        return finish(results)


@lru_cache(maxsize=1)
def default_engine() -> SearchEngine:
    """进程内复用不可变片段快照。资料审核变更后重启或清理缓存。"""
    return SearchEngine(KnowledgeRepository())


def search_knowledge_base(query: str, top_k: int = 5, *, filters: dict | None = None,
                          include_cases: bool = False, as_of: str | None = None,
                          mode: str = "bm25", threshold: float = -1.0, recall_k: int = 20,
                          rrf_k: int = 60, rerank: bool = False, device: str = "auto",
                          fusion: str | None = None, w_bm25: float = 1., w_dense: float = 1.5,
                          rerank_limit: int | None = None, protect: int = 1, expand: bool | None = None,
                          allow_rerank: bool = True, trace: dict | None = None,
                          event: dict | None = None, original: str | None = None) -> list[dict]:
    """通用资料和传感器检索。可显式启用外部文献案例，项目案例始终独立隔离。"""
    return default_engine().search(query, top_k, filters=filters, include_cases=include_cases, as_of=as_of,
        mode=mode, threshold=threshold, recall_k=recall_k, rrf_k=rrf_k, rerank=rerank, device=device,
        fusion=fusion, w_bm25=w_bm25, w_dense=w_dense, rerank_limit=rerank_limit, protect=protect,
        expand=expand, allow_rerank=allow_rerank, trace=trace, event=event, original=original,
        farm_id=event["farm_id"] if event else None, asset_id=event["asset_id"] if event else None)


def search_sensor_knowledge(query: str, top_k: int = 5, *, filters: dict | None = None,
                            as_of: str | None = None, mode: str = "bm25", threshold: float = -1.0,
                            recall_k: int = 20, rrf_k: int = 60, rerank: bool = False,
                            device: str = "auto", trace: dict | None = None,
                            event: dict | None = None) -> list[dict]:
    """按基础传感器编号、完整特征或中英文术语查询。"""
    return search_knowledge_base(query, top_k, filters={**(filters or {}), "source_type": "sensor"},
        as_of=as_of, mode=mode, threshold=threshold, recall_k=recall_k, rrf_k=rrf_k, rerank=rerank, device=device,
        trace=trace, event=event)


def search_historical_cases(query: str, event_id: str | int, top_k: int = 5, *,
                            filters: dict | None = None, as_of: str | None = None, mode: str = "bm25",
                            threshold: float = -1.0, recall_k: int = 20, rrf_k: int = 60,
                            rerank: bool = False, device: str = "auto", trace: dict | None = None) -> list[dict]:
    """从 Phase 1 取当前事件边界。历史库未审核任何案例时返回空列表。"""
    from ..tools import get_event_metadata
    meta = _verified_history.get() or get_event_metadata(event_id)
    if "error" in meta or normalize_id(meta["event_id"]) != normalize_id(event_id):
        raise ValueError("无法确定当前事件，拒绝查询历史案例")
    return default_engine().search(query, top_k, filters=filters, history_for=meta, as_of=as_of,
        mode=mode, threshold=threshold, recall_k=recall_k, rrf_k=rrf_k, rerank=rerank, device=device, trace=trace)
