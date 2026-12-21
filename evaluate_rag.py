"""运行开发集探索与六个真实场景。每次写入独立目录，避免覆盖旧报告。"""
import argparse
import json
from datetime import datetime
from pathlib import Path

from src.context.context_builder import build_context
from src.paths import PROJECT
from src.retrieval.search import default_engine
from src.evaluation.retrieval import load_dev, explore


def write(path: Path, obj) -> None:
    with path.open("x", encoding="utf-8") as stream:
        json.dump(obj, stream, ensure_ascii=False, indent=2, allow_nan=False)


def run(device: str, rerank_enabled: bool, modes: list[str]) -> Path:
    folder = PROJECT / "evaluation"
    dev = load_dev(folder)
    pending = json.loads((folder / "retrieval_pending_review.json").read_text(encoding="utf-8"))
    questions = {item["id"]: item["query"] for item in pending}
    cases = [(58, "P01"), (58, "P02"), (58, "P03"), (58, "P04"),
             (49, "P05"), (55, "P05"), (36, "P06")]
    engine = default_engine()
    out = PROJECT / "reports/phase3" / datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out.mkdir(parents=True)
    summary = {"scope": "仅限历史复核。开发集候选未独立标注，不能作为正式性能结果。",
               "knowledge": engine.repository.stats(), "split": "dev", "test_evaluated": False,
               "latency": "预热后一次，含过滤和查询编码，不含证据读取。P95 用线性插值。",
               "device": device, "experiments": {}}
    print(out, flush=True)
    for name, mode, rerank in (("A", "bm25", False), ("B", "dense", False),
                               ("C", "hybrid", False), ("D", "hybrid", True)):
        if name not in modes or (rerank and not rerank_enabled):
            summary["experiments"][name] = {"status": "disabled"}
            continue
        options = dict(mode=mode, rerank=rerank, device=device, recall_k=20, rrf_k=60, top_k=5)
        if mode != "bm25" and "embedding" not in summary:
            from src.retrieval.vector_search import dense_index
            summary["embedding"] = dense_index(engine.repository.chunks, device).stats
        if rerank:
            from src.retrieval.reranker import reranker
            summary["reranker"] = reranker(device).config
        stats, rows = explore(engine, dev, options)
        summary["experiments"][name] = dict(options=options, status="completed", exploratory=stats)
        write(out / f"{name}_dev.json", rows)
        print(name, stats, flush=True)
        # 每个场景单独保存完整证据、两路名次、来源与阶段耗时。
        for event, qid in cases:
            data = build_context(event, questions[qid], **options)
            write(out / f"{name}_event_{event}_{qid}.json", data)
        comparison = {}
        for qid in list(questions)[:6]:
            trace = {}
            hits = engine.search(questions[qid], trace=trace, **options)
            comparison[qid] = dict(question=questions[qid], trace=trace, top5=hits)
        write(out / f"{name}_questions.json", comparison)
    write(out / "summary.json", summary)
    return out


if __name__ == "__main__":
    p = argparse.ArgumentParser()
    p.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    p.add_argument("--rerank", action="store_true")
    p.add_argument("--arms", nargs="+", choices=list("ABCD"), default=list("ABCD"))
    args = p.parse_args()
    run(args.device, args.rerank, args.arms)
