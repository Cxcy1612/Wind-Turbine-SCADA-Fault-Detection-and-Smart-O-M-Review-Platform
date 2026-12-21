from ..evidence.repository import Repository
from ..evidence.schemas import Record
from . import _safe


@_safe
def get_streaming_episodes(event_id: str | int) -> Record:
    """查询同一来源、同一机组且在融合缓冲区内的 V5 告警。"""
    event = Repository().event(event_id)
    return event.result(streaming_detection=event.streaming())
