"""可选交叉编码器，保留原双路名次与 RRF 分数。"""
from functools import lru_cache
from math import isfinite
from time import perf_counter
from typing import Protocol

from ..knowledge.embeddings import LocalONNX


class CrossEncoder(Protocol):
    def score(self, query: str, passages: list[str]) -> list[float]: ...


class BGEReranker(LocalONNX):
    def __init__(self, device: str = "auto"):
        super().__init__("reranker", device, batch_size=4, max_length=384)

    def score(self, query: str, passages: list[str]) -> list[float]:
        pairs = [(query, p) for p in passages]
        return [float(v) for batch in self.batches(pairs) for v in batch.reshape(-1)]


@lru_cache(maxsize=1)
def reranker(device: str = "auto") -> BGEReranker:
    return BGEReranker(device)


def rerank_hits(query: str, hits: list[dict], model: CrossEncoder, cache=None, stats=None) -> list[dict]:
    start = perf_counter()
    passages = [h["title"] + "\n" + h["content"] for h in hits]
    if cache is None or not hasattr(model, "config"):
        scores = model.score(query, passages)
    else:
        scores = cache.compute("pair", model.config, query, passages,
                               lambda batch: model.score(query, batch), stats)
    if len(scores) != len(hits) or not all(map(isfinite, scores)):
        raise ValueError("重排输出无效")
    ordered = sorted([dict(hit, rerank_score=s) for hit, s in zip(hits, scores)],
                     key=lambda h: (-h["rerank_score"], h["rrf_rank"]))
    elapsed = (perf_counter() - start) * 1000
    for rank, hit in enumerate(ordered, 1):
        hit.update(rerank_rank=rank, rank_gain=hit["rrf_rank"] - rank, rerank_ms=elapsed)
    return ordered
