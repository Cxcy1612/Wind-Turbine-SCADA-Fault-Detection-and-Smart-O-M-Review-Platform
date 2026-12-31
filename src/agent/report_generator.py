"""受控模板。生成器只消费经过工具和 Gate 校验的本轮事实。"""
from typing import Protocol
from .state import AgentState


class ReportGenerator(Protocol):
    def generate(self, state: AgentState) -> str: ...


STATUS = {"normal":"正常","anomaly":"异常","review_required":"需要人工复核"}
ERRORS = {"sensor_not_found":"字典中没有该编号，无法确定物理意义。",
          "event_not_found":"找不到该事件，请核对事件编号。",
          "scope_mismatch":"事件或机组边界不匹配，已停止读取。"}


class ChineseReport:
    def generate(self, state: AgentState) -> str:
        s = state
        m = s["model_evidence"]
        lines = [f"问题　{s['user_query']}"]
        if s["clarification"]:
            lines.append(s["clarification"])
        if s["evidence_status"]=="out_of_domain":
            lines.append("该问题超出风电运维知识范围，本次不提供解释。")
        from .governance import REASONS
        if s["stop_reason"] in REASONS:
            detail=s["tool_history"][-1].get("stop_reason") if s["tool_history"] else None
            lines.append("取证停止　"+REASONS.get(detail,REASONS[s["stop_reason"]])+"。保留已核实结果，缺少进一步独立证据，请人工核对。")
        if s["errors"]:
            code = s["errors"][-1]["code"]
            lines.append(ERRORS.get(code,"工具执行失败，所需证据未完整取得。")+f"（{code}）")
        if s["stop_reason"].endswith("budget"):
            lines.append("本轮执行已达到预算上限，以下只列出已取得的证据。")
        if m:
            w = m["analysis_window"]
            lines.append(f"事件事实　风场 {m['farm_id']}，机组 {m['asset_id']}，Event {m['event_id']}。"
                         f"分析窗口从 {w['start']} 至 {w['end']}。[fusion]")
        if o := m.get("offline_prediction"):
            lines.append(f"离线模型　窗口判断为{STATUS[o['final_status']]}，异常投票比例 "
                         f"{o['anomaly_vote_fraction']:.2%}，模型平均异常概率 "
                         f"{o['mean_anomaly_probability']:.2%}。[offline]")
        if v := m.get("streaming_detection"):
            lines.append(f"流式回放　原归档全程 {v['full_replay_episode_count']} 段告警，"
                         f"与本事件相关 {v['related_episode_count']} 段，"
                         f"{'存在' if v['meaningful_detected'] else '未发现'}有效流式检测证据。[evaluation, episodes]")
        if a := m.get("early_warning"):
            note = "预警证据不可用"
            if a["evidence_available"]:
                note = (f"最早提前 {a['earliest_lead_time_days']:.4f} 天，累计预警 "
                        f"{a['total_pre_window_warning_hours']:g} 小时"
                        if a["pre_window_warning_detected"] else "回看期未检出窗口前预警")
            lines.append(f"ConvAE　{note}。提前预警不能单独确认真实故障。[convae, warnings, fusion]")
        sensor = s["sensor_evidence"]
        if desc := sensor.get("description"):
            stat = {"std":"标准差","avg":"均值","max":"最大值","min":"最小值"}.get((s["sensor"] or desc["base_signal"]).split("_")[-1])
            lines.append(f"测点说明　{s['sensor']} 对应 {desc['physical_description']}，"
                         f"单位 {desc['unit'] or '未提供'}。"+(f"当前特征为{stat}。" if stat else "")+"[dictionary]")
        if sensor.get("top_sensors"):
            lines.append("预警期平均重构误差排名 [features, errors, warnings]")
            for h in sensor["top_sensors"][:3]:
                lines.append(f"  {h['feature']}　{h['physical_description']}　{h['mean_reconstruction_error']:.5f}")
            lines.append("误差反映模型重构偏差，不能单独确认部件损坏。")
        elif "top_sensors" in sensor:
            lines.append("本事件无预警期测点排名。[warnings, errors]")
        if s["gap_source"]:
            for gap in s["time_gaps"]:
                location = "窗口内" if gap["inside_interval"] else "窗口外"
                lines.append(f"数据质量　{location}相邻记录 {gap['previous_time']} 至 {gap['next_time']} "
                             f"间缺少 {gap['missing_grid_steps']} 个采样时点。[gaps]")
            if not s["time_gaps"]:
                lines.append("截至分析窗口末，审计表未列出本事件的采样间断。[gaps]")
        if f := m.get("fusion_result"):
            status = f["integrated_final_status"]
            lines.append(f"原始融合判断　{STATUS[status]}（{status}）。[fusion]")
            if s["model_conflict"]:
                lines.append("冲突分析　完整窗口的离线判断为正常，时间维度存在异常证据。"
                             "各模型覆盖的时段不同，保留原人工复核要求。[fusion]")
            elif status=="anomaly":
                lines.append("原模型记录支持异常判断，仍需独立核实设备状态。[fusion]")
            elif status=="normal":
                lines.append("当前模型证据支持正常判断，不能排除所有设备问题。[fusion]")
        if s["knowledge_evidence"]:
            lines.append("知识依据与可能解释（适用性须结合现场核实）")
            for h in s["knowledge_evidence"]:
                lines.append(f"  [{h['chunk_id']}] {h['content']}（{h['source']}）")
        elif s["knowledge_status"]=="insufficient_evidence":
            lines.append("缺少通过校验的知识，不能据此给出具体参数或维修结论。")
        lines.extend(dict.fromkeys(s["reasons"]))
        if s["gap_risk"] or s["intent"]=="data_quality_query":
            lines.append("建议核查独立启停日志、通信状态与运行记录。采样缺失本身不能证明停机。")
        elif m:
            lines.append("建议核对同步测点、机组工况与告警时序，必要时由运维人员复核。")
        sources = dict(m.get("evidence_source",{}))
        sources.update(sensor.get("description",{}).get("evidence_source",{}))
        if s["gap_source"]:
            sources["gaps"] = s["gap_source"]
        if sources:
            lines.append("证据来源")
            lines.extend(f"  [{k}] {path}" for k,path in sources.items())
        lines.append("适用范围　仅供历史复核。检索分数不代表设备故障概率。")
        return "\n".join(lines)
