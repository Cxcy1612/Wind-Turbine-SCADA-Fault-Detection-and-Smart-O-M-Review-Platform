"""只评估检索，文档级二元相关性。未审核的开发候选只作为探索性参照。"""
import math
import json
from pathlib import Path
from time import perf_counter

import numpy as np


def metrics_at_5(ranking: list[str], relevant: set[str]) -> dict | None:
    """以不同文档首次出现的顺序计分。无标注正例时不把空结果当成正确答案。"""
    if not relevant:
        return None
    docs = list(dict.fromkeys(ranking))[:5]
    positions = [i for i, doc in enumerate(docs, 1) if doc in relevant]
    dcg = sum(1 / math.log2(i + 1) for i in positions)
    ideal = sum(1 / math.log2(i + 1) for i in range(1, min(len(relevant), 5) + 1))
    return {"Hit@1": float(1 in positions), "Recall@5": len(positions) / len(relevant), "Precision@5": len(positions) / 5,
            "Hit@5": float(bool(positions)), "MRR@5": 1 / positions[0] if positions else 0.0,
            "NDCG@5": dcg / ideal}


def load_dev(folder: Path) -> list[dict]:
    """测试集只读取问题检查交集，不取其候选、不运行测试集检索。"""
    def read(split):
        return json.loads((folder / f"retrieval_{split}.json").read_text(encoding="utf-8-sig"))
    dev = read("dev")
    def normalize(text):
        return "".join(text.casefold().split())
    held_out = {normalize(r["query"]) for r in read("test")}
    if any(normalize(r["query"]) in held_out for r in dev):
        raise ValueError("开发集与预留测试集存在重叠")
    return dev


def explore(engine, samples: list[dict], options: dict) -> tuple[dict, list]:
    """预热后统计端到端检索耗时，包含查询向量化与过滤，不含事件读取和模型初始化。"""
    engine.search("SCADA 温度", **options)
    runs = []
    for sample in samples:
        trace = {}
        start = perf_counter()
        hits = engine.search(sample["query"], trace=trace, **options)
        elapsed = (perf_counter() - start) * 1000
        provisional = metrics_at_5([h["doc_id"] for h in hits], set(sample["candidate_ids"]))
        runs.append(dict(query=sample["query"], unreviewed_candidates=sample["candidate_ids"],
                         elapsed_ms=elapsed, top5=hits, trace=trace, exploratory_only=provisional))
    scored = [r["exploratory_only"] for r in runs if r["exploratory_only"] is not None]
    elapsed = [r["elapsed_ms"] for r in runs]
    means = {key: float(np.mean([m[key] for m in scored])) for key in scored[0]} if scored else {}
    return dict(samples=len(runs), provisional_positive_queries=len(scored), **means,
                mean_ms=float(np.mean(elapsed)), p95_ms=float(np.percentile(elapsed, 95))), runs
