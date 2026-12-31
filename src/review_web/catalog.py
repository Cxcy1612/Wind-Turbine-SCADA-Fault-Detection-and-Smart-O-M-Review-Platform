"""复核清单的只读投影。清单只批量读取一次 Fusion 索引，不加载图或传感器明细。"""
from datetime import datetime
import re

from ..context.context_builder import event_gaps
from ..evidence.repository import FILES, Repository
from ..evidence.validators import EvidenceError, check_public, require, status, field
from ..paths import AUDIT
from ..retrieval.evidence_gate import with_model

# 证据定位由“事件编号 + 来源代号”组成。归档路径、原始行和标签不进 Web 响应。
SOURCES = {
    "E0": "事件元数据", "E1": "离线检测 V2", "E2": "流式告警 V5",
    "E3": "ConvAE 预警记录", "E4": "三源融合记录", "E5": "测点重构误差",
    "E6": "采样间断审计", "E7": "传感器字典",
}
# 仅翻译 Fusion 已有的关系代号，绝不重新投票或从概率反推状态。
REASONS = {
    "consistent_low_model_evidence": "离线判断正常，流式检测没有有效告警，回看期未检出预警。",
    "offline_uncertain_with_temporal_support": "离线判断仍有不确定性，时序检测提供了异常线索，需要人工核对。",
    "offline_uncertain_without_strong_temporal_support": "离线判断仍有不确定性，时序证据不足以进一步确认。",
    "offline_abnormal_without_independent_confirmation": "离线检测提示异常，缺少流式检测或提前预警的独立支持。",
    "multi_source_abnormal_support": "离线检测和时序检测均提供了异常线索，仍需结合现场记录核实。",
    "temporal_evidence_conflicts_with_offline_normal": "离线判断正常，时序证据提示异常。两者覆盖的时段不同，需要人工复核。",
}


def summary(items: list[dict]) -> dict:
    pending = [e for e in items if e["fusion_status"] == "review_required"]
    return {
        "total": len(items), "asset_count": len({(e["farm_id"], e["asset_id"]) for e in items}),
        "review_required": len(pending), "conflicts": sum(e["model_conflict"] for e in items),
        "review_without_conflict": sum(not e["model_conflict"] for e in pending),
        "anomaly": sum(e["fusion_status"] == "anomaly" for e in items),
        "normal": sum(e["fusion_status"] == "normal" for e in items),
    }


def _row(data: dict) -> dict:
    # 与 Agent 共用冲突定义，不能把所有 review_required 都算作冲突。
    gate = with_model({"status": "sufficient", "requires_human_review": False, "reasons": []},
                      data, [], "历史事件复核")
    require(bool(re.fullmatch("[A-Za-z0-9_-]{1,32}", data["farm_id"])), "farm_id")
    require(bool(re.fullmatch("[0-9]{1,18}", data["asset_id"])), "asset_id")
    return dict(event_id=int(data["event_id"]), farm_id=data["farm_id"], asset_id=data["asset_id"],
                analysis_window=data["analysis_window"], fusion_status=gate["model_status"],
                model_conflict=gate["model_conflict"])


def project(data: dict, gaps: list[dict] | None) -> dict:
    """明细字段显式挑选。零次、未检出和无数据始终分开表示。"""
    row = _row(data)
    off = data.get("offline_prediction")
    stream = data.get("streaming_detection")
    early = data.get("early_warning")
    relation = data["fusion_result"].get("three_source_relationship")
    reason = REASONS.get(relation) if data["fusion_result"].get("three_source_explanation") else None
    warning = early["pre_window_warning_detected"] if early and early["evidence_available"] else None
    if reason and relation == "temporal_evidence_conflicts_with_offline_normal" and stream:
        # 关联包含窗口前后缓冲区，不能把相邻告警段都当作窗口内有效告警。
        if warning and not stream["related_episode_count"]:
            reason = "离线判断正常，流式检测无关联告警，但 ConvAE 在窗口前发出预警。检测时段不同，需人工复核。"
        elif stream["meaningful_detected"]:
            extra = "，ConvAE 也在窗口前发出预警" if warning else ""
            reason = f"离线整窗判断正常，但流式检测发现有效告警段{extra}。分时段证据与整窗判断不一致，需人工复核。"
        elif stream.get("streaming_pattern") == "pre_window_alert_only" and not warning:
            reason = "离线整窗判断正常，流式关联告警仅出现在窗口前。融合记录保留冲突，需人工复核。"
    limits = []
    if gaps is None:
        limits.append("缺少间断审计表，无法核对采样连续性。")
    elif gaps:
        limits.append("采样间断不能证明停机，需查阅独立启停日志。")
    if warning is False:
        limits.append("未检出提前预警不能证明机组正常。")
    elif warning is None:
        limits.append("缺少可用的提前预警证据。")
    else:
        limits.append("提前预警是异常线索，不能单独确认设备故障。")
    if not off or not stream or not reason:
        limits.append("部分检测结果或融合解释缺失，依据不足。")
    sensors = data.get("sensor_evidence", {}).get("top_sensors", [])
    ids = ["E0", "E4"]
    for key, present in [("E1", off), ("E2", stream), ("E3", early), ("E5", sensors), ("E6", gaps is not None)]:
        if present:
            ids.append(key)
    return dict(
        **row, reason=reason or "依据不足，未获得可核对的融合解释。", limitations=limits,
        offline=None if not off else dict(status=off["final_status"], probability=off["mean_anomaly_probability"]),
        streaming=None if not stream else dict(count=stream["related_episode_count"],
                                               meaningful=stream["meaningful_detected"],
                                               buffer_hours=stream["buffer_hours"]),
        convae=dict(detected=warning, lead_days=early["earliest_lead_time_days"] if warning else None,
                    lookback_days=early["lookback_days"] if early else None,
                    hours=early["total_pre_window_warning_hours"] if warning else None),
        sensors=[dict(feature=s["feature"], mean_error=s["mean_reconstruction_error"]) for s in sensors],
        gaps=gaps, sources={k: SOURCES[k] for k in sorted(ids)},
    )


def _fusion(event) -> dict:
    """只允许展示层缺少说明文字。保留原状态和关系校验，不向 Agent 补造解释。"""
    try:
        return event.fusion()
    except EvidenceError as exc:
        if (exc.code, exc.field) != ("missing_field", "three_source_explanation"):
            raise
        raw = event.repo.row("fusion", event.key)
        return dict(integrated_final_status=status(raw, "integrated_final_status"),
                    three_source_relationship=field(raw, "three_source_relationship"),
                    three_source_explanation=None)


class Archive:
    source = "archive"

    def __init__(self, root=None):
        self.root = root

    def _repo(self) -> Repository:
        repo = Repository() if self.root is None else Repository(self.root)
        if not all((repo.root / FILES[k]).is_file() for k in
                   ("fusion", "offline", "evaluation", "episodes", "convae", "manifest")):
            raise EvidenceError("file_not_found", "archive")
        return repo

    def rows(self) -> list[dict]:
        repo = self._repo()
        rows = []
        for key in sorted(repo.index("fusion"), key=int):
            event = repo.event(key)
            item = event.result(fusion_result=_fusion(event))
            check_public(item)
            rows.append(_row(item))
        require(bool(rows), "archive", "missing_data")
        return rows

    def detail(self, event_id: int) -> dict:
        event = self._repo().event(event_id)
        data = event.result(offline_prediction=event.offline(), streaming_detection=event.streaming(),
                            early_warning=event.warnings, sensor_evidence=event.sensors(),
                            fusion_result=_fusion(event))
        check_public(data)
        # 与 evidence_validator 保持一致，窗口末之后的审计明细不使用。
        gaps = None
        if (AUDIT / "time_gaps.csv").is_file():
            gaps = [g for g in event_gaps(event.key) if datetime.fromisoformat(g["next_time"]) <= event.end]
        return project(data, gaps)
