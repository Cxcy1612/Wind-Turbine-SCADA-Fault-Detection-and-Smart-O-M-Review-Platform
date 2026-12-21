from ..evidence.repository import Repository
from ..evidence.schemas import EventEvidence, Failure, Record
from . import _safe


@_safe
def get_event_metadata(event_id: str | int) -> Record:
    """读取事件所属风场、机组和分析窗口。"""
    event = Repository().event(event_id)
    return event.result()


@_safe
def get_fusion_result(event_id: str | int) -> Record:
    """只读原始三源融合状态和冲突原因。"""
    event = Repository().event(event_id)
    return event.result(fusion_result=event.fusion())


@_safe
def get_event_evidence(event_id: str | int) -> EventEvidence | Failure:
    """整合指定历史事件的五类证据及可追溯来源。"""
    event = Repository().event(event_id)
    return event.evidence()
