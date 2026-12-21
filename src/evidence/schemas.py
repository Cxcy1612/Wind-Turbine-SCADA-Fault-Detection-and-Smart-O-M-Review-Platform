"""工具返回原生 JSON 类型。时间使用 ISO 8601，编号使用字符串。"""
from typing import TypedDict, Any

Record = dict[str, Any]


class Window(TypedDict):
    start: str
    end: str


class Metadata(TypedDict):
    farm_id: str
    asset_id: str
    event_id: str
    analysis_window: Window


class EventEvidence(Metadata):
    offline_prediction: Record
    streaming_detection: Record
    early_warning: Record
    sensor_evidence: Record
    fusion_result: Record
    evidence_source: dict[str, str]


class Failure(TypedDict):
    error: dict[str, str]
