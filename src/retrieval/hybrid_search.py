"""RRF 只融合名次，不把 BM25 分数与余弦相似度直接相加。"""
from math import isfinite


def rrf(bm25: list[dict], dense: list[dict], k: int = 60) -> list[dict]:
    return weighted_rrf(bm25, dense, k, 1., 1.)


def weighted_rrf(bm25: list[dict], dense: list[dict], k: int = 60,
                 w_bm25: float = 1., w_dense: float = 1.5) -> list[dict]:
    """缺席一路贡献为零。等权时完全复现原排序及同分规则。"""
    if type(k) is not int or k < 1:
        raise ValueError("rrf_k 必须为正整数")
    if not all(isfinite(x) and x > 0 for x in (w_bm25, w_dense)):
        raise ValueError("两路权重必须有限且为正")
    combined = {}
    for label, hits, weight in (("bm25", bm25, w_bm25), ("dense", dense, w_dense)):
        for rank, hit in enumerate(hits, 1):
            key = hit["chunk_id"]
            if not isfinite(hit["score"]):
                raise ValueError("无效召回分数")
            result = combined.setdefault(key, dict(hit, bm25_rank=None, bm25_score=None,
                                                   dense_rank=None, dense_score=None, rrf_score=0.0))
            # 一路中重复出现同一个片段，只采纳第一次（排名最高的）结果。
            if result[label + "_rank"] is not None:
                continue
            result[label + "_rank"] = rank
            result[label + "_score"] = hit["score"]
            result["rrf_score"] += weight / (k + rank)
            result["score"] = result["rrf_score"]
    ordered = sorted(combined.values(), key=lambda r: (-r["score"], r["chunk_id"]))
    for rank, hit in enumerate(ordered, 1):
        hit["rrf_rank"] = rank
    return ordered


def protected_pool(hits: list[dict], limit: int | None, protect: int = 1) -> list[dict]:
    """预留每路前 N，再按融合顺序补足预算。入池后仍由交叉编码器决定名次。"""
    if type(protect) is not int or protect < 0:
        raise ValueError("保护深度必须是非负整数")
    if limit is None:
        return hits
    if type(limit) is not int or limit < 1:
        raise ValueError("重排预算必须为正整数")
    keep = {h["chunk_id"] for h in hits if any(
        h[key] is not None and h[key] <= protect for key in ("bm25_rank", "dense_rank"))}
    if len(keep) > limit:
        raise ValueError("重排预算不足以保护两路候选")
    for h in hits:
        if len(keep) >= limit:
            break
        keep.add(h["chunk_id"])
    return [h for h in hits if h["chunk_id"] in keep]
