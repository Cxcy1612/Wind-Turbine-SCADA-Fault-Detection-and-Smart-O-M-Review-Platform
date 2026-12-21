"""用本地融合清单核查全部事件。只读编号，其他字段只通过 Phase 1 工具查询。"""
from __future__ import annotations

import argparse
import csv
from collections import Counter
from pathlib import Path

from .bridge import event_summary, make_query
from .retrieval import KnowledgeIndex

ROOT = Path(__file__).resolve().parent.parent
DEFAULT_CSV = ROOT / "outputs/explanation/three_source_explanation_fusion/integrated_logged_event_evidence.csv"


def ids_from_csv(path: Path) -> list[int]:
    if not path.is_file():
        raise ValueError("没有找到融合清单。请用 --index 指定正确版本的 integrated_logged_event_evidence.csv")
    with path.open(encoding="utf-8-sig", newline="") as stream:
        reader = csv.DictReader(stream)
        if not reader.fieldnames or reader.fieldnames.count("event_id") != 1:
            raise ValueError("融合清单中缺少唯一的 event_id 列")
        ids = []
        for row in reader:
            value = (row["event_id"] or "").strip()
            if not value.isdecimal():
                raise ValueError("清单中有无法解析的事件编号")
            ids.append(int(value))
    if not ids or len(set(ids)) != len(ids):
        raise ValueError("没有事件或存在重复编号，需要先核对风场与版本")
    return ids


def check(ids, fetch=None):
    counts = Counter()
    counts["total"] = len(ids)
    index = KnowledgeIndex()
    for n in ids:
        try:
            summary = event_summary(n, fetch)
            query = make_query("", summary)
            if not query:
                counts["without_sensor_results"] += 1
            else:
                counts["with_sensor_results"] += 1
                if index.search(query):
                    counts["with_keyword_hit"] += 1
            counts["read_ok"] += 1
        except (ValueError, RuntimeError, OSError, KeyError, TypeError) as exc:
            counts["errors"] += 1
            if counts["errors"] <= 3:
                print(f"事件 {n} 未通过，错误类型 {type(exc).__name__}。用 --event-id {n} 单独查看。")
    return counts


def main():
    p = argparse.ArgumentParser(description="使用 Phase 1 工具只读检查本地事件")
    p.add_argument("--index", type=Path, default=DEFAULT_CSV)
    args = p.parse_args()
    try:
        counts = check(ids_from_csv(args.index))
    except (ValueError, OSError, csv.Error) as exc:
        p.error(str(exc))
    print(f"读取成功 {counts['read_ok']}/{counts['total']}，失败 {counts['errors']}")
    print(f"有测点排名 {counts['with_sensor_results']}，无测点排名 {counts['without_sensor_results']}")
    print(f"有关键词匹配的记录 {counts['with_keyword_hit']}。这只检查流程连通性，不评价检索质量。")
    if counts["errors"]:
        raise SystemExit(1)


if __name__ == "__main__":
    main()
