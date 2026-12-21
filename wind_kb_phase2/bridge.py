"""只通过 Phase 1 公开函数取数。未找到数据或版本不兼容时明确停止。"""
from __future__ import annotations

import math
import re


def _public_string(value: object) -> str:
    if not isinstance(value, str) or len(value) > 350 or re.search(
        r"[\r\n\\]|[a-z]:[/\\]|/(?:home|users|mnt|tmp)/|event_\d+_(?:anomaly|normal)|actual_label|ground_truth",
        value, re.I
    ):
        raise ValueError("公开测点字段不符合预期，请在本地核对 Phase 1 输出")
    return value.strip()


def event_summary(event_id: int, fetch=None) -> dict:
    """fetch 为测试用依赖注入点。生产调用 get_event_evidence 一次，避免重复读表。"""
    if type(event_id) is not int or event_id < 0:
        raise ValueError("事件编号必须是非负整数")
    if fetch is None:
        try:
            from src.tools import get_event_evidence
        except ImportError as exc:
            raise RuntimeError(
                "未能导入 src.tools.get_event_evidence。请在含有 src 和 outputs 的项目根目录运行，"
                "或先仅使用 --query 验证独立检索。"
            ) from exc
        fetch = get_event_evidence
    record = fetch(event_id)
    if not isinstance(record, dict) or "error" in record:
        raise ValueError("Phase 1 未成功读取该事件，请先运行原有 demo_evidence.py 检查。")
    if str(record.get("event_id")) != str(event_id):
        raise ValueError("返回的事件编号与请求不一致")
    block = record.get("sensor_evidence")
    fusion = record.get("fusion_result")
    if not isinstance(block, dict) or not isinstance(block.get("top_sensors"), list):
        raise ValueError("未读到 sensor_evidence.top_sensors，请按本地实际字段调整 bridge.py")
    if not isinstance(fusion, dict) or not isinstance(fusion.get("integrated_final_status"), str):
        raise ValueError("未读到 fusion_result.integrated_final_status，请按本地实际字段调整 bridge.py")
    selected = []
    for row in block["top_sensors"][:3]:
        if not isinstance(row, dict) or not row.get("feature"):
            raise ValueError("传感器记录缺少 feature")
        err = row.get("mean_reconstruction_error")
        if err is not None and (type(err) not in (int, float) or not math.isfinite(err)):
            raise ValueError("重构误差字段不是有限数值")
        selected.append({
            "feature": _public_string(row["feature"]),
            "physical_description": _public_string(row.get("physical_description") or ""),
            "mean_reconstruction_error": err,
        })
    return {
        "event_id": str(event_id),
        "status": _public_string(fusion["integrated_final_status"]),
        "sensors": selected,
        "source": "src.tools.get_event_evidence",
    }


def make_query(question: str, summary: dict | None) -> str:
    """事件的传感器名称和物理描述参与检索，不把原决策、标签或事件号送进索引。"""
    parts = [question.strip()]
    if summary and summary["sensors"]:
        for item in summary["sensors"]:
            parts.extend([item["feature"], item["physical_description"]])
        parts.append("自编码器 重构误差")
    return " ".join(t for t in parts if t)
