"""读取 UTF-8 文档。只从指定输入导入，拒绝未声明字段和错误来源类型。"""
import json
from dataclasses import replace
from pathlib import Path

from wind_kb_phase2.retrieval import CARDS, card_document, read_cards
from ..evidence.repository import Repository, ROOT, FILES
from .schemas import Document, normalize_id


def load_cards() -> list[Document]:
    """沿用原包的严格字段校验，保留原文、适用边界和定位章节。"""
    return [replace(card_document(r), origin=CARDS.relative_to(ROOT).as_posix())
            for r in read_cards()]


def load_sensors() -> list[Document]:
    """仅访问基础信号字典，不读取单个事件的传感器排名或标签。"""
    repo = Repository()
    docs = []
    for base in repo.index("dictionary"):
        info = repo.describe(base)
        title = info["physical_description"]
        unit = info["unit"]
        stats = info["statistics_type"]
        # 当前字典来自 Wind Farm C，不能跨风场沿用相同编号。
        content = f"{base} | {title} | {unit or '单位未提供'} | {stats}"
        # 仅做术语翻译，不推断故障或传感器所属部件。
        aliases = {"voltage": "电压", "temperature": "温度", "temp.": "温度",
                   "current": "电流", "pressure": "压力", "wind speed": "风速",
                   "power": "功率", "rms": "均方根", "bearing": "轴承"}
        keywords = tuple(v for k, v in aliases.items() if k in title.lower())
        docs.append(Document(doc_id=f"C.{base}", sensor_id=base, source_type="sensor",
                             title=title, content=content, farm_id="C", keywords=keywords,
                             source=FILES["dictionary"], origin=FILES["dictionary"], section=base))
    return docs


def load_file(path: Path, source_type: str = "general", *, origin: str | None = None,
              raw: bytes | None = None) -> list[Document]:
    """读取单个文本、Markdown、JSON 对象/数组或每行一个对象的 JSONL。"""
    label = origin or path.name
    text = (path.read_bytes() if raw is None else raw).decode("utf-8-sig")
    ext = path.suffix.lower()
    if ext in {".txt", ".md", ".markdown"}:
        rows = [{"content": text}]
    elif ext == ".json":
        value = json.loads(text)
        rows = value if isinstance(value, list) else [value]
    elif ext == ".jsonl":
        rows = [json.loads(line) for line in text.splitlines() if line.strip()]
    else:
        raise ValueError("不支持的文件类型")
    if not rows:
        raise ValueError("资料为空")
    docs = []
    for i, row in enumerate(rows, 1):
        allowed = {"doc_id", "title", "source", "source_type", "source_url", "farm_id", "asset_id",
                   "event_id", "sensor_id", "timestamp", "available_at", "component", "scope",
                   "content", "section", "keywords", "interpretation"}
        if not isinstance(row, dict) or set(row) - allowed or row.get("source_type", source_type) != source_type:
            raise ValueError("知识文档字段或来源类型不符合约定")
        data = row.copy()
        for key in ("event_id", "farm_id", "asset_id"):
            if data.get(key) is not None:
                data[key] = normalize_id(data[key])
        words = data.pop("keywords", [])
        if not isinstance(words, list) or not all(isinstance(w, str) for w in words):
            raise ValueError("keywords 应为字符串列表")
        if any(v is not None and not isinstance(v, str) for v in data.values()):
            raise ValueError("文档字段类型错误")
        if not data.get("content") or data.get("title", "") is None:
            raise ValueError("文档正文或标题无效")
        data.setdefault("doc_id", f"{label}:{i}")
        data.setdefault("source", label)
        data.update(source_type=source_type, origin=label, keywords=tuple(words))
        docs.append(Document(**data))
    return docs
