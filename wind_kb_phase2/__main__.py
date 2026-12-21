"""保留原知识卡检索入口。无测点、无问题时不构造虚假查询。"""
import argparse
import json

from .bridge import event_summary, make_query
from .retrieval import search_knowledge_base


def run(query: str = "", event_id: int | None = None, top_k: int = 5,
        include_cases: bool = False, fetch=None) -> dict:
    """可独立查询，或通过公开工具取一次事件摘要。"""
    event = event_summary(event_id, fetch) if event_id is not None else None
    terms = make_query(query, event)
    if not terms and event is None:
        raise ValueError("请提供问题或事件编号")
    hits = search_knowledge_base(terms, top_k, include_cases=include_cases) if terms else []
    return {"event": event, "query": terms, "matches": hits}


def main() -> None:
    parser = argparse.ArgumentParser(description="查询原始风电知识卡")
    parser.add_argument("--query", default="")
    parser.add_argument("--event-id", type=int)
    parser.add_argument("--top-k", type=int, default=5)
    parser.add_argument("--include-cases", action="store_true")
    parser.add_argument("--json", action="store_true")
    args = parser.parse_args()
    try:
        data = run(args.query, args.event_id, args.top_k, args.include_cases)
    except (OSError, RuntimeError, ValueError) as exc:
        parser.error(str(exc))
    if args.json:
        print(json.dumps(data, ensure_ascii=False, indent=2, allow_nan=False))
        return
    if data["event"]:
        print(json.dumps(data["event"], ensure_ascii=False))
    print("检索词", data["query"] or "无")
    if not data["matches"]:
        print("没有可用的匹配资料。")
    for hit in data["matches"]:
        print(hit["doc_id"], hit["title"], hit["score"])
        print(hit["text"], hit["interpretation"])
        print(hit["source"], hit["section"], hit["source_url"])


if __name__ == "__main__":
    main()
