"""按段落、句子优先切分，最后才按长度硬切。"""
from dataclasses import fields
from .schemas import Chunk, Document


def split_document(doc: Document, max_chars: int = 600, overlap: int = 60) -> list[Chunk]:
    """保留原文和稳定序号。重叠必须小于片段长度，每次至少前进一个字符。"""
    if not 0 <= overlap < max_chars:
        raise ValueError("要求 0 <= overlap < max_chars")
    metadata = {f.name: getattr(doc, f.name) for f in fields(Document) if f.name != "content"}
    text = doc.content.strip()
    chunks = []
    start = 0
    while start < len(text):
        end = min(len(text), start + max_chars)
        if end < len(text):
            lower = start + max(overlap, max_chars // 2)
            cut = max(text.rfind(mark, lower, end) for mark in ("\n", "。", "！", "？", ". "))
            if cut >= lower:
                end = cut + 1
        piece = text[start:end].strip()
        if piece:
            chunks.append(Chunk(**metadata, content=piece,
                                chunk_id=f"{doc.doc_id}#{len(chunks) + 1:04d}"))
        if end == len(text):
            break
        start = end - overlap
    return chunks
