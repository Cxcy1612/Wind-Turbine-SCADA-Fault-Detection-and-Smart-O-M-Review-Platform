"""Phase 3.5 CPU 对照。只读开发候选和既有待审问题，不在独立测试集打分。"""
import argparse
import json
import platform
from collections import Counter
from datetime import datetime
from statistics import mean
from time import perf_counter

import numpy as np

from src.paths import PROJECT
from src.retrieval.search import default_engine
from src.retrieval.vector_search import dense_index
from src.retrieval.reranker import reranker
from src.evaluation.retrieval import load_dev, metrics_at_5
from src.context.context_builder import build_context
from src.evidence.repository import Repository

ARMS = {
    "A": dict(mode="bm25"), "B": dict(mode="dense"), "C": dict(mode="hybrid"),
    "D": dict(mode="hybrid_rerank"),
    "E": dict(mode="hybrid", fusion="weighted"),
    "F": dict(mode="auto"),
    "dynamic_weights": dict(mode="hybrid", fusion="dynamic"),
    "weighted_expand": dict(mode="hybrid", fusion="weighted", expand=True),
    "top20": dict(mode="hybrid_rerank", rerank_limit=20),
    "top10": dict(mode="hybrid_rerank", rerank_limit=10),
    "top5": dict(mode="hybrid_rerank", rerank_limit=5),
    "unprotected5": dict(mode="hybrid_rerank", rerank_limit=5, protect=0),
}
CASES = [(58, "sensor_140_std 是什么？"), (58, "高压电网第二相电压波动意味着什么？"),
         (58, "voltage unbalance"), (58, "为什么 Event 58 需要人工复核？"),
         (36, "Event 36 的数据间断能够证明停机吗？"), (58, "量子隧穿效应是什么？"),
         (58, "sensor_99999_std 是什么？"), (58, "齿轮箱维修时端盖螺栓拧紧扭矩是多少？"),
         (58, "为什么需要人工复核？")]


def save(path, data):
    with path.open("x", encoding="utf8") as f:
        json.dump(data, f, ensure_ascii=False, indent=2, allow_nan=False)


def elapsed(start):
    return (perf_counter() - start) * 1000


def split_stats(folder):
    """只对候选数量做结构统计。空候选不参加相关性均值。"""
    stats = {}
    for split in ("dev", "test"):
        data = json.loads((folder / f"retrieval_{split}.json").read_text(encoding="utf-8-sig"))
        counts = [len(set(x["candidate_ids"])) for x in data]
        scores = [min(5, n)/5 for n in counts]
        stats[split] = dict(counts=counts, precision_ceiling_all=mean(scores),
                            precision_ceiling_positive=mean(v for v in scores if v))
    return stats


def samples(folder):
    data = [dict(id=f"dev{i}", **item, group="dev", ood=not item["candidate_ids"])
            for i, item in enumerate(load_dev(folder), 1)]
    pending = json.loads((folder/"retrieval_pending_review.json").read_text(encoding="utf8"))
    for p in pending:
        if p["id"] in {"P02", "P03", "P08", "P11"}:
            data.append(dict(id=p["id"], query=p["query"], candidate_ids=p["candidate_ids"],
                             group="pilot", ood=p["kind"] == "无关问题"))
    return data


def measure(engine, sample, options):
    trace = {}
    start = perf_counter()
    hits = engine.search(sample["query"], device="cpu", trace=trace, **options)
    ms = elapsed(start)
    stages = trace["stages"]
    last = list(stages.values())[-1]["results"][:5] if stages else []
    raw = [h["doc_id"] for h in last]
    gate = trace["evidence_gate"]
    cited = [h["doc_id"] for h in hits if h["chunk_id"] in gate["accepted_evidence"]]
    candidate = set(sample["candidate_ids"])
    # 旧方案的原排名与门控后可引用结果分开统计，防止把统一规则收益归给召回模型。
    failed = []
    if candidate and not candidate.intersection(raw):
        failed.append("前五未命中候选")
    if sample["ood"] and raw:
        failed.append("原始召回含域外误匹配")
    if candidate and not cited:
        failed.append("正候选问题被拒绝")
    return dict(**sample, raw=raw, cited=cited, raw_rejected=not raw, rejected=not cited,
                failures=failed + gate["reasons"], ms=ms, proposal_ms=stages.get("reranker", {}).get("ms", 0),
                trace=trace, raw_metrics=metrics_at_5(raw, candidate), metrics=metrics_at_5(cited, candidate))


def aggregate(rows):
    """重复只增加计时观测数，不将重复次数当作独立问题数。"""
    def quality(key, rejection):
        scored = [r[key] for r in rows if r[key] is not None]
        metrics = {m: mean(s[m] for s in scored) for m in scored[0]} if scored else {}
        for label, predicate in [("OOD_rejection", lambda r: r["ood"]),
                                 ("false_rejection", lambda r: bool(r["candidate_ids"]))]:
            group = [r[rejection] for r in rows if predicate(r)]
            metrics[label] = mean(group) if group else None
        return metrics
    times = [r["ms"] for r in rows]
    counters = Counter()
    for r in rows:
        for role, stats in r["trace"]["cache"].items():
            counters.update({role+"_"+k: v for k, v in stats.items()})
    return dict(queries=len({r["id"] for r in rows}), calls=len(rows),
                raw=quality("raw_metrics", "raw_rejected"), gated=quality("metrics", "rejected"),
                mean_ms=mean(times), p95_ms=float(np.percentile(times, 95)),
                rerank_ms=mean(r["proposal_ms"] for r in rows), cache=dict(counters))


def regression(out):
    for i, (event, query) in enumerate(CASES, 1):
        save(out/f"case_{i:02d}.json", build_context(event, query, mode="auto", device="cpu"))
    checks = []
    for key, row in Repository().index("fusion").items():
        ctx = build_context(int(key), "需要核对哪些异常证据？", mode="auto", device="cpu")
        fusion = ctx["event_evidence"]["fusion_result"]
        ok = all(fusion[k] == row[k] for k in fusion)
        if not ok or any(h["event_id"] for h in ctx["knowledge"]):
            raise ValueError(f"事件 {key} 回归失败")
        checks.append(dict(event_id=key, unchanged=ok, fusion=fusion["integrated_final_status"],
                           gate=ctx["evidence_gate"], trace=ctx["retrieval"]))
    if len(checks) != 58:
        raise ValueError("事件数异常")
    save(out/"regression.json", checks)


def run(repeats=3):
    if repeats < 2:
        raise ValueError("至少重复两轮")
    out = PROJECT/"reports/phase35"/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out.mkdir(parents=True)
    print(out, flush=True)
    folder = PROJECT/"evaluation"
    data = samples(folder)
    start = perf_counter()
    engine = default_engine()
    cold = dict(repository_ms=elapsed(start))
    start = perf_counter()
    index = dense_index(engine.repository.chunks, "cpu")
    cold.update(encoder_and_index_ms=elapsed(start), index=index.stats)
    start = perf_counter()
    model = reranker("cpu")
    cold.update(reranker_load_ms=elapsed(start), reranker=model.config)
    summary = dict(scope="历史复核，候选未审核，只供探索", python=platform.python_version(),
                   repeats=repeats, splits=split_stats(folder), test_scored=False, cold=cold, arms={})
    save(out/"cold.json", cold)
    for arm, options in ARMS.items():
        # 预热问题不参与任何指标。每轮每题先清推理缓存，再立即测相同问题命中。
        engine.cache.clear()
        warm = measure(engine, dict(id="warm", query="SCADA 温度异常与模型预警如何综合复核",
                                   candidate_ids=[], ood=False), options)
        groups = {"miss": [], "repeat": []}
        for i in range(repeats):
            for sample in data[i:]+data[:i]:
                engine.cache.clear()
                for name, rows in groups.items():
                    rows.append(dict(iteration=i+1, **measure(engine, sample, options)))
        result = dict(options=options, warmup_ms=warm["ms"])
        for name, rows in groups.items():
            result[name] = aggregate(rows)
            result[name]["dev"] = aggregate([r for r in rows if r["group"] == "dev"])
        save(out/f"{arm}.json", dict(warmup=warm, **groups))
        summary["arms"][arm] = result
        print(arm, result["miss"]["mean_ms"], result["repeat"]["mean_ms"], flush=True)
    save(out/"summary.json", summary)
    regression(out)
    print("58 events OK", flush=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--repeats", type=int, default=3)
    run(parser.parse_args().repeats)
