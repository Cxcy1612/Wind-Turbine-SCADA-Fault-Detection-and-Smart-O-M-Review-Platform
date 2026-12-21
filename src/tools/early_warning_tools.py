from ..evidence.repository import Repository
from ..evidence.schemas import Record
from . import _safe


@_safe
def get_early_warning(event_id: str | int) -> Record:
    """读取事件前 ConvAE 预警和截取后的时间段。"""
    event = Repository().event(event_id)
    return event.result(early_warning=event.warnings)
