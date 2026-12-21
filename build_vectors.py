"""仅对已审核知识库做增量向量化，输出本次缓存命中情况。"""
import argparse
import json
from src.retrieval.search import default_engine
from src.retrieval.vector_search import dense_index


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--device", choices=["auto", "cpu", "cuda"], default="auto")
    parser.add_argument("--batch-size", type=int, default=4)
    args = parser.parse_args()
    index = dense_index(default_engine().repository.chunks, args.device, args.batch_size)
    print(json.dumps(index.stats, ensure_ascii=False, indent=2))
