"""公开工具入口。失败时只返回可安全展示的错误码和字段代号。"""
from functools import wraps
from typing import Callable
from ..evidence.schemas import Record
from ..evidence.validators import EvidenceError, check_public


def _safe(func: Callable) -> Callable:
    """统一工具边界，禁止将内部文件名、原始 CSV 行或异常栈发送给 Agent。"""
    @wraps(func)
    def call(*args, **kwargs) -> Record:
        try:
            data = func(*args, **kwargs)
            check_public(data)
            return data
        except EvidenceError as exc:
            return {"error": {"code": exc.code, "field": exc.field}}
        except (OSError, OverflowError, ValueError):
            return {"error": {"code": "invalid_data", "field": "source"}}
    return call


from .offline_tools import get_offline_prediction
from .streaming_tools import get_streaming_episodes
from .early_warning_tools import get_early_warning
from .sensor_tools import get_sensor_description, get_sensor_errors
from .fusion_tools import get_event_metadata, get_event_evidence, get_fusion_result
from .knowledge_tools import search_knowledge_base, search_sensor_knowledge, search_historical_cases
