"""更新本轮证据，复用检索工具内的 check_knowledge 与 Phase 3.5 的 with_model。"""
from datetime import datetime
from ..context.context_builder import event_gaps
from ..paths import AUDIT
from ..retrieval.evidence_gate import with_model
from .state import AgentState


def update_evidence(s: AgentState) -> dict:
    task, result = s["current_task"], s["result"]
    update = dict(completed_tasks=s["completed_tasks"]+[task], result={}, current_task={})
    progress = False
    if "retrieval" in result:
        info = result["retrieval"]
        # 已在执行器中交叉核对 gate 的通过和拒绝清单，更新时再次限制引用。
        accepted = set(info["accepted"]) - set(info["rejected"])
        unique = {h["chunk_id"]:h for h in s["knowledge_evidence"]}
        before = len(unique)
        unique.update({h["chunk_id"]:h for h in result["data"] if h["chunk_id"] in accepted})
        progress = len(unique)>before
        update.update(retrieval=s["retrieval"]+[info],knowledge_evidence=list(unique.values()),
                      knowledge_status="sufficient" if unique else "insufficient_evidence",
                      knowledge_sources=[{k:h.get(k) for k in ("doc_id","chunk_id","source","source_url","section")}
                                         for h in unique.values()])
    elif "data" in result:
        data = result["data"]
        if "base_signal" in data:
            progress = not s["sensor_evidence"].get("description")
            update["sensor_evidence"] = dict(s["sensor_evidence"],description=data)
        else:
            old = s["model_evidence"]
            model = {**old,**data,"evidence_source":{**old.get("evidence_source",{}),**data["evidence_source"]}}
            end = datetime.fromisoformat(model["analysis_window"]["end"])
            if "streaming_detection" in data:
                # 原融合和回放统计保持原值。禁止把窗口后告警的明细当成本窗口证据。
                stream = data["streaming_detection"]
                model["streaming_detection"] = dict(stream, episodes=[
                    item for item in stream["episodes"] if datetime.fromisoformat(item["end_time"])<=end])
            progress = old != model
            update.update(model_evidence=model,farm_id=model["farm_id"],asset_id=model["asset_id"])
            if "sensor_evidence" in model:
                update["sensor_evidence"] = model["sensor_evidence"]
            if "fusion_result" in model:
                update["model_status"] = model["fusion_result"]["integrated_final_status"]
            if (AUDIT/"time_gaps.csv").is_file():
                update.update(time_gaps=[g for g in event_gaps(model["event_id"])
                                        if datetime.fromisoformat(g["next_time"])<=end],
                              gap_source="reports/CARE_v1_Wind_Farm_C/time_gaps.csv")
    if s["tool_history"] and "new_evidence" in s["tool_history"][-1]:
        progress=s["tool_history"][-1]["new_evidence"]>0
    update["no_progress"] = 0 if progress else s["no_progress"]+1
    return update


def validate(s: AgentState) -> dict:
    model = s["model_evidence"]
    status = s["knowledge_status"]
    reasons = []
    if s["retrieval"] and not s["knowledge_evidence"]:
        reasons.extend(s["retrieval"][-1]["reasons"] or ["没有通过审核和时间校验的可引用知识"])
    if status=="not_requested":
        status = "sufficient" if model or s["sensor_evidence"] else "insufficient_evidence"
    if s["intent"]=="sensor_analysis" and not (s["sensor_evidence"].get("description")
                                             or s["sensor_evidence"].get("top_sensors")):
        status = "insufficient_evidence"
        reasons.append("没有可用的测点说明或预警期误差排名")
    if s["intent"]=="early_warning_analysis" and not model.get("early_warning",{}).get("evidence_available"):
        status = "insufficient_evidence"
        reasons.append("当前事件缺少可用的提前预警证据")
    if s["intent"]=="fault_explanation":
        status = "insufficient_evidence"
        reasons.append("模型与知识可用于解释异常线索，现有证据不足以确认设备故障根因")
    standstill = {}
    if s["intent"]=="data_quality_query":
        if not s["gap_source"]:
            reasons.append("无法取得间断审计表")
            status = "insufficient_evidence"
        # 告警段与异常分数均不等价于独立的机组启停记录。
        if "停机" in s["user_query"] or "停转" in s["user_query"]:
            # 当前白名单没有启停日志通道。列出实际核过的材料，避免将缺记录写成设备未停机。
            standstill = dict(checked_sources=list(model.get("evidence_source",{})),
                              gap_audit_available=bool(s["gap_source"]), independent_records=[],
                              conclusion="unverified")
            reasons.append("现有模型输出和采样间断不能证明设备停机，缺少独立启停记录")
            status = "insufficient_evidence"
    if s["errors"]:
        status = "insufficient_evidence"
    gate = dict(status=status,reasons=reasons,requires_human_review=status=="insufficient_evidence")
    if "fusion_result" in model:
        gate = with_model(gate,model,s["time_gaps"],s["user_query"])
        if gate["model_conflict"] and s["intent"]!="data_quality_query":
            gate["status"] = "conflicting_evidence"
    return dict(standstill_check=standstill,model_conflict=gate.get("model_conflict",False),gap_risk=gate.get("gap_risk",False),
                requires_human_review=gate["requires_human_review"],reasons=list(dict.fromkeys(gate["reasons"])),
                evidence_status=gate["status"])
