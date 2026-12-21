"""候选范围内的精确余弦检索，统一使用 chunk_id 寻址。"""
from functools import lru_cache
from typing import Protocol, Sequence

import numpy as np
from ..knowledge.embeddings import BGEEmbedder, VectorCache, normalize
from ..knowledge.schemas import Chunk, Embedder


class VectorBackend(Protocol):
    """后续 FAISS/Qdrant 必须在打分前应用允许集合。"""
    def search(self, query: np.ndarray, allowed: list[str], k: int, threshold: float) -> list[tuple[str, float]]: ...


class NumpyBackend:
    def __init__(self, ids: list[str], matrix: np.ndarray):
        self.positions = {key: i for i, key in enumerate(ids)}
        if len(self.positions) != len(ids) or len(ids) != len(matrix):
            raise ValueError("向量与片段编号无法一一对应")
        self.matrix = normalize(matrix)

    def search(self, query: np.ndarray, allowed: list[str], k: int, threshold: float) -> list[tuple[str, float]]:
        if not -1 <= threshold <= 1 or k < 1:
            raise ValueError("相似度阈值或 k 非法")
        positions = [self.positions[key] for key in allowed]
        # 只在授权候选上做点积，避免先全库取前 k 导致漏召回或泄漏。
        scores = np.clip(self.matrix[positions] @ normalize([query])[0], -1, 1)
        hits = [(cid, float(s)) for cid, s in zip(allowed, scores) if s >= threshold]
        return sorted(hits, key=lambda x: (-x[1], x[0]))[:k]


class DenseIndex:
    def __init__(self, chunks: Sequence[Chunk], encoder: Embedder, config: dict,
                 cache: VectorCache | None = None):
        self.encoder = encoder
        cache = cache or VectorCache()
        matrix = cache.sync(chunks, encoder, config)
        self.backend: VectorBackend = NumpyBackend([c.chunk_id for c in chunks], matrix)
        self.stats = cache.stats

    def search(self, query: str, candidates: list[dict], top_k: int, threshold: float,
               cache=None, stats=None) -> list[dict]:
        lookup = {c["chunk_id"]: c for c in candidates}
        if cache is None:
            vector = self.encoder.encode([query])[0]
        else:
            vector = cache.compute("vector", {"namespace": self.stats["namespace"]}, query,
                                   [query], self.encoder.encode, stats)[0]
        return [dict(lookup[cid], score=score) for cid, score in
                self.backend.search(vector, list(lookup), top_k, threshold)]


@lru_cache(maxsize=1)
def dense_index(chunks: tuple, device: str = "auto", batch_size: int = 4) -> DenseIndex:
    encoder = BGEEmbedder(device, batch_size)
    return DenseIndex(chunks, encoder, encoder.config)
