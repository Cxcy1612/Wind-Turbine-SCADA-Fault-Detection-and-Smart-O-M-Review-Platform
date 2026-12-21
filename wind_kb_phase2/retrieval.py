"""只用标准库实现小规模 BM25 检索。每行 JSON 是一个已经切好的知识片段。"""
from __future__ import annotations

import json
from pathlib import Path

from src.retrieval.bm25 import BM25, tokenize
from src.knowledge.schemas import Document

CARDS = Path(__file__).resolve().parent / "data" / "cards.jsonl"
KINDS = {"reference", "literature_case"}
TEXT_FIELDS = ("doc_id", "title", "text", "interpretation", "source", "source_url", "section")
FIELDS = set(TEXT_FIELDS) | {"kind", "scope", "keywords", "publication_year"}



def read_cards(path: Path = CARDS) -> list[dict]:
    """固定字段白名单。事件输出、模型文件和原始 SCADA 不参与建库。"""
    seen, cards = set(), []
    with Path(path).open(encoding="utf-8-sig") as handle:
        for line_no, line in enumerate(handle, start=1):
            if not line.strip():
                continue
            try:
                row = json.loads(line)
            except json.JSONDecodeError as exc:
                raise ValueError(f"第 {line_no} 行 JSON 解析失败") from exc
            if not (
                isinstance(row, dict)
                and set(row) == FIELDS
                and all(isinstance(row[k], str) and row[k].strip() for k in TEXT_FIELDS)
                and row["doc_id"] not in seen
                and isinstance(row["kind"], str) and row["kind"] in KINDS
                and row["scope"] == "retrospective_only"
                and row["source_url"].startswith("https://")
                and isinstance(row["keywords"], list) and row["keywords"]
                and all(isinstance(s, str) and s.strip() for s in row["keywords"])
                and (row["publication_year"] is None or type(row["publication_year"]) is int)
            ):
                raise ValueError(f"第 {line_no} 行字段不符合知识卡格式，或 doc_id 重复")
            # 兼容接口与新入口采用相同的内容隔离检查。
            card_document(row)
            cards.append(row)
            seen.add(row["doc_id"])
    if not cards:
        raise ValueError("未找到知识卡")
    return cards


def card_document(row: dict) -> Document:
    """把已有知识卡映射为统一文档，保留适用边界与原始出处。"""
    return Document(doc_id=row["doc_id"], title=row["title"], content=row["text"],
                    source_type="general" if row["kind"] == "reference" else "literature_case",
                    keywords=tuple(row["keywords"]),
                    **{k: row[k] for k in ("source", "source_url", "section", "interpretation",
                                          "publication_year", "scope")})


class KnowledgeIndex(BM25):
    """小型内存索引。案例默认不参与索引，也不会影响默认的 IDF。"""
    def __init__(self, path: Path = CARDS, *, include_cases: bool = False):
        self.cards = [r for r in read_cards(path) if include_cases or r["kind"] == "reference"]
        if not self.cards:
            raise ValueError("没有可用的通用知识卡")
        super().__init__(self.cards)


def search_knowledge_base(query: str, top_k: int = 5, *, include_cases: bool = False) -> list[dict]:
    """供 Python 工具层调用。重复调用时可直接复用 KnowledgeIndex 实例。"""
    return KnowledgeIndex(include_cases=include_cases).search(query, top_k)
