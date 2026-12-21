"""所有报错只暴露来源代号和字段名，避免带出含真实标签的路径或原始行。"""
import math
import re
from datetime import datetime
from typing import Any


class EvidenceError(ValueError):
    def __init__(self, code: str, field: str):
        self.code = code
        self.field = field
        super().__init__(f"{code}: {field}")


def require(condition: bool, field: str, code: str = "invalid_data") -> None:
    if not condition:
        raise EvidenceError(code, field)


def identifier(value: str | int) -> str:
    text = str(value).strip()
    require(bool(re.fullmatch(r"[0-9]{1,18}", text)), "event_id", "invalid_id")
    return str(int(text))


def field(row: dict, key: str) -> str:
    value = row.get(key)
    require(isinstance(value, str) and bool(value.strip()), key, "missing_field")
    return value.strip()


def number(value: Any, key: str, maximum: float = math.inf) -> float:
    try:
        n = float(value)
    except (ValueError, TypeError, OverflowError):
        raise EvidenceError("invalid_number", key) from None
    require(math.isfinite(n) and 0 <= n <= maximum, key, "invalid_number")
    return n


def count(row: dict, key: str) -> int:
    n = number(field(row, key), key)
    require(n.is_integer(), key)
    return int(n)


def flag(row: dict, key: str) -> bool:
    v = field(row, key).lower()
    require(v in ("true", "false"), key)
    return v == "true"


def stamp(row: dict, key: str) -> datetime:
    try:
        t = datetime.fromisoformat(field(row, key))
    except EvidenceError:
        raise
    except ValueError:
        raise EvidenceError("invalid_time", key) from None
    require(t.tzinfo is None, key)
    return t


def interval(row: dict, start: str, end: str) -> tuple[datetime, datetime]:
    a, b = stamp(row, start), stamp(row, end)
    require(a <= b, end, "invalid_interval")
    return a, b


def status(row: dict, key: str) -> str:
    value = field(row, key)
    require(value in {"normal", "anomaly", "review_required"}, key)
    return value


# 防止将原始记录、真实标签和本机路径透传给调用者。预测类别是允许的。
BLOCKED = set("""
actual_binary actual_label component_name description event_description
event_label event_level_status failure_type fault_description maintenance_action
metadata_label prediction_correct recorded_diagnosis label diagnosis ground_truth
source_file asset_csv pre_exclusion_days normal_validation_end
""".split())


def check_public(data: Any) -> None:
    """白名单投影后的第二道检查，也用于审计历史 JSONL。"""
    if isinstance(data, dict):
        for k, v in data.items():
            require(k.lower() not in BLOCKED, "restricted_field", "unsafe_output")
            check_public(v)
    elif isinstance(data, list):
        for item in data:
            check_public(item)
    elif isinstance(data, str):
        require(not re.search(r"(?i)[a-z]:[\\/]|event_\d+_(normal|anomaly)\b|/Users/|/home/", data),
                "restricted_path", "unsafe_output")
    elif isinstance(data, float):
        require(math.isfinite(data), "non_finite")
