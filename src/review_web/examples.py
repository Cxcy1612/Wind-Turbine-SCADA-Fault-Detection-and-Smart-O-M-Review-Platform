"""无归档时可独立运行的合成演示。所有编号及测量值都是虚构的，不读取或写入实验目录。"""
from copy import deepcopy
from ..evidence.validators import EvidenceError
from .catalog import project


def _sample(number, asset, status, relation, off, count, lead, gaps):
    raw = dict(event_id=str(number), farm_id="DEMO", asset_id=asset,
               analysis_window={"start": "2024-03-01T00:00:00", "end": "2024-03-03T00:00:00"},
               fusion_result=dict(integrated_final_status=status,
                                  three_source_relationship=relation,
                                  three_source_explanation="合成示例" if relation else ""),
               offline_prediction=None if off is None else dict(final_status=off[0], mean_anomaly_probability=off[1]),
               streaming_detection=None if count is None else dict(related_episode_count=count,
                                                                  buffer_hours=24, meaningful_detected=count > 0),
               early_warning=None if lead is None else dict(evidence_available=True,
                   pre_window_warning_detected=lead > 0, earliest_lead_time_days=lead,
                   total_pre_window_warning_hours=2 if lead else 0, lookback_days=14))
    return project(raw, gaps)


class Examples:
    source = "example"

    def __init__(self):
        self.items = [
            _sample(9001, "701", "review_required", "temporal_evidence_conflicts_with_offline_normal",
                    ("normal", 0.17), 0, 3.25, []),
            _sample(9002, "702", "normal", "consistent_low_model_evidence", ("normal", 0.06), 0, 0, []),
            _sample(9003, "701", "anomaly", "multi_source_abnormal_support", ("anomaly", 0.81), 2, 0,
                    [dict(previous_time="2024-03-01 11:50:00", next_time="2024-03-01 13:00:00",
                          inside_interval=True, missing_grid_steps=6)]),
            _sample(9004, "703", "review_required", "", None, None, None, None),
        ]

    def rows(self):
        fields = ("event_id", "asset_id", "farm_id", "fusion_status", "model_conflict", "analysis_window")
        return [{k: e[k] for k in fields} for e in self.items]

    def detail(self, event_id):
        for item in self.items:
            if item["event_id"] == event_id:
                return deepcopy(item)
        raise EvidenceError("event_not_found", "fusion")

    @staticmethod
    def reply(item, query):
        # 不把合成资料混进正式知识库。这里没有 Agent，也不伪造校验结果与复核建议。
        lines = ["合成示例 · 仅演示页面交互", item["reason"]]
        if "停机" in query or "间断" in query:
            lines.append("缺少独立启停记录，无法判断机组是否停机。")
        if "预警" in query and item["convae"]["detected"]:
            lines.append(f"示例预警比参考时刻早 {item['convae']['lead_days']} 天。")
        lines.extend(item["limitations"])
        return dict(answer="\n".join(lines), citations={}, requires_human_review=None,
                    generation="example", validation_passed=None, evidence_status="example")
