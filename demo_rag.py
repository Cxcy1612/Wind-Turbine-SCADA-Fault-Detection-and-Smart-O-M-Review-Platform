"""输出完整的结构化上下文，全程离线。"""
import argparse
import json

from src.context.context_builder import build_context
from src.retrieval.router import MODES


def main() -> None:
    parser = argparse.ArgumentParser(description="风电 SCADA 事后复核，输出模型证据和检索排名")
    parser.add_argument("--mode", choices=MODES, default="bm25")
    parser.add_argument("--fusion", choices=["standard", "weighted", "dynamic"])
    parser.add_argument("--w-bm25", type=float, default=1.)
    parser.add_argument("--w-dense", type=float, default=1.5)
    parser.add_argument("--rerank-limit", type=int)
    parser.add_argument("--protect", type=int, default=1)
    parser.add_argument("--expand", action=argparse.BooleanOptionalAction, default=None)
    parser.add_argument("--no-auto-rerank", action="store_true")
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--rerank", action="store_true")
    parser.add_argument("--threshold", type=float, default=-1.0)
    parser.add_argument("--recall-k", type=int, default=20)
    parser.add_argument("--rrf-k", type=int, default=60)
    parser.add_argument("--event-id", type=int, required=True)
    parser.add_argument("--query", default="")
    parser.add_argument("--top-k", type=int, default=5)
    args = parser.parse_args()
    try:
        context = build_context(args.event_id, args.query, args.top_k, mode=args.mode, device=args.device,
                                rerank=args.rerank, threshold=args.threshold, recall_k=args.recall_k,
                                rrf_k=args.rrf_k, fusion=args.fusion, w_bm25=args.w_bm25,
                                w_dense=args.w_dense, rerank_limit=args.rerank_limit,
                                protect=args.protect, expand=args.expand, allow_rerank=not args.no_auto_rerank)
    except (OSError, ValueError, RuntimeError, ImportError) as exc:
        parser.error(str(exc))
    print(json.dumps(context, ensure_ascii=False, indent=2, allow_nan=False))


if __name__ == "__main__":
    main()
