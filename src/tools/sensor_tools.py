from ..evidence.repository import Repository
from ..evidence.schemas import Record
from . import _safe


@_safe
def get_sensor_errors(event_id: str | int, top_k: int = 5) -> Record:
    """按预警期平均重构误差降序取前 top_k 个特征，无预警时列表为空。"""
    event = Repository().event(event_id)
    return event.result(sensor_evidence=event.sensors(top_k))


@_safe
def get_sensor_description(sensor: str) -> Record:
    """按基础信号或完整特征名查询物理描述、单位和统计类型。"""
    return Repository().describe(sensor)
