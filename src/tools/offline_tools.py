from ..evidence.repository import Repository
from ..evidence.schemas import Record
from . import _safe


@_safe
def get_offline_prediction(event_id: str | int) -> Record:
    """读取 V2 外折投票预测及稳定性。"""
    event = Repository().event(event_id)
    return event.result(offline_prediction=event.offline())
