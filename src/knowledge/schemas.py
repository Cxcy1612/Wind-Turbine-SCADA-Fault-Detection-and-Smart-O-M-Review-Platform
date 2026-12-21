"""不可变文档和片段；来源信息与片段一起传递。"""
from dataclasses import dataclass, asdict
from datetime import datetime
from typing import Protocol, Sequence
import re


def parse_time(value: str) -> datetime:
    """只接受带时分的 ISO 时间，避免把发布日期误作午夜已可用。"""
    if not isinstance(value, str) or not re.match(r"^\d{4}-\d\d-\d\d[T ]\d\d:\d\d", value):
        raise ValueError("时间必须包含日期、小时和分钟")
    return datetime.fromisoformat(value.replace("Z", "+00:00"))


def normalize_id(value: str | int) -> str:
    """消除数字编号前导零，避免同一事件用不同写法绕过过滤。"""
    if type(value) not in (str, int) or not str(value).strip():
        raise ValueError("编号不能为空")
    s = str(value).strip()
    return str(int(s)) if s.isdecimal() else s


@dataclass(frozen=True, kw_only=True)
class Document:
    doc_id: str
    content: str
    source: str
    source_type: str
    source_url: str | None = None
    farm_id: str | None = None
    asset_id: str | None = None
    sensor_id: str | None = None
    component: str | None = None
    event_id: str | None = None
    timestamp: str | None = None
    available_at: str | None = None
    title: str = ""
    section: str | None = None
    interpretation: str | None = None
    keywords: tuple[str, ...] = ()
    scope: str = "retrospective_only"
    publication_year: int | None = None
    origin: str | None = None

    def __post_init__(self) -> None:
        for k in ("doc_id", "content", "source"):
            if not isinstance(getattr(self, k), str) or not getattr(self, k).strip():
                raise ValueError(f"缺少 {k}")
        if self.source_type not in {"general", "sensor", "manual", "historical_case", "literature_case"}:
            raise ValueError("未知资料类型")
        if self.scope not in {"retrospective_only", "time_verified"}:
            raise ValueError("未知时间范围")
        for t in (self.timestamp, self.available_at):
            if t is not None:
                parse_time(t)
        if self.scope == "time_verified" and not self.available_at:
            raise ValueError("已验证时间的资料必须提供 available_at")
        if self.source_type == "historical_case":
            if not all((self.event_id, self.farm_id, self.asset_id, self.timestamp)):
                raise ValueError("案例必须有风场、机组、事件和发生时间")
        elif self.event_id is not None:
            raise ValueError("项目事件只能进入历史案例区")
        if self.source_url and not self.source_url.startswith("https://"):
            raise ValueError("来源 URL 只接受 HTTPS")
        # 检查内容和出处。不能只检查字典键，文本中也可能有标签。
        unsafe = re.compile(r"(?i)actual_(?:label|binary)|event_label|metadata_label|prediction_correct|"
                            r"\blabel\s*[:=]|事件标签|真实类别|真实故障类型|"
                            r"ground[_ ]truth|recorded_diagnosis|maintenance_action|event_description|"
                            r"fault_description|failure_type|真实标签|事后诊断|维修结论|"
                            r"event_\d+_(?:normal|anomaly)|[a-z]:[\\/](?!/)|/home/|/users/")
        body = " ".join(str(x) for x in asdict(self).values() if x is not None)
        if unsafe.search(body) or (self.source_type != "historical_case" and
                                   re.search(r"(?i)(?:\bevent|事件)[ _#-]*\d+", body)):
            raise ValueError("资料包含受限字段或事件信息")


@dataclass(frozen=True, kw_only=True)
class Chunk(Document):
    chunk_id: str

    def as_card(self) -> dict:
        """转换为原 BM25 的输入格式；返回时仍保留统一元数据。"""
        return {**asdict(self), "keywords": list(self.keywords), "text": self.content}


class Embedder(Protocol):
    """后续可替换的批量向量编码接口。当前不下载或调用模型。"""

    def encode(self, texts: Sequence[str]) -> Sequence[Sequence[float]]: ...
