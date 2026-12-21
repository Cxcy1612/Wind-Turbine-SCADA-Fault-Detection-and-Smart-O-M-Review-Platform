"""正式库使用明确的来源清单，放入目录的文件不会自动进入检索。"""
import hashlib
import json
import unicodedata
from collections import Counter
from pathlib import Path
from typing import Iterable

from ..evidence.repository import ROOT
from .loaders import load_cards, load_sensors, load_file
from .chunking import split_document
from .schemas import Document

KB = ROOT / "knowledge_base"
TYPES = {"manuals": "manual", "historical_cases": "historical_case",
         "sensor": "sensor", "general": "general"}


def approved_documents(base: Path = KB) -> Iterable[Document]:
    """审核清单绑定文件内容。未审核、替换或越界的文件禁止进入正式库。"""
    approvals = json.loads((base / "approved.json").read_text(encoding="utf-8-sig"))
    for name, digest in approvals.items():
        path = (base / name).resolve()
        folder = name.split("/")[0]
        if folder not in TYPES or not path.is_relative_to(base.resolve() / folder):
            raise ValueError("审核文件超出对应知识目录")
        raw = path.read_bytes()
        if hashlib.sha256(raw).hexdigest() != digest:
            raise ValueError("文件与审核版本不一致")
        yield from load_file(path, TYPES[folder], origin=name, raw=raw)


class KnowledgeRepository:
    """以 doc_id 和规范化全文同时去重，保留重复内容的来源记录。"""

    def __init__(self, documents: Iterable[Document] | None = None):
        if documents is None:
            documents = [*load_cards(), *load_sensors(), *approved_documents()]
        self.documents = []
        self.duplicates = []
        seen_ids, seen_text = set(), {}
        for doc in documents:
            if doc.doc_id in seen_ids:
                raise ValueError("doc_id 重复")
            seen_ids.add(doc.doc_id)
            normalized = " ".join(unicodedata.normalize("NFKC", doc.content).casefold().split())
            if normalized in seen_text:
                self.duplicates.append((doc.doc_id, doc.source, seen_text[normalized]))
                continue
            seen_text[normalized] = doc.doc_id
            self.documents.append(doc)
        self.chunks = tuple(c for d in self.documents for c in split_document(d))

    def stats(self) -> dict:
        return {"documents": len(self.documents), "chunks": len(self.chunks),
                "duplicates": len(self.duplicates),
                "by_source": dict(Counter(d.source_type for d in self.documents))}


if __name__ == "__main__":
    print(json.dumps(KnowledgeRepository().stats(), ensure_ascii=False, indent=2))
