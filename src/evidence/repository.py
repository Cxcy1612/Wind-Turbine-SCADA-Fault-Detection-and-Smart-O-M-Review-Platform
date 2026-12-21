"""只读访问已保存的实验快照，不导入训练脚本，不加载模型。"""
import csv
import json
import re
from collections import defaultdict
from datetime import timedelta
from functools import cached_property
from pathlib import Path

from .schemas import EventEvidence, Metadata, Record
from .validators import (EvidenceError, count, field, flag, identifier,
                         interval, number, require, stamp, status)

ROOT = Path(__file__).resolve().parents[2]
OFFLINE = "outputs/offline_detection/event_level_ml_vote_final/"
STREAM = "outputs/streaming_detection/farmC_general_multidetector_v5_"
CAE = "outputs/predict_detection/all_turbines_autoencoders_improved/"
FUSION = "outputs/explanation/three_source_explanation_fusion/"
FILES = {
    "offline": OFFLINE + "ml_event_predictions.csv",
    "evaluation": STREAM + "evaluation/event_level_streaming_evaluation.csv",
    "episodes": STREAM + "all/all_stream_detected_episodes.csv",
    "convae": CAE + "all_turbines_event_results.csv",
    "dictionary": CAE + "parsed_feature_description.csv",
    "fusion": FUSION + "integrated_logged_event_evidence.csv",
    "manifest": FUSION + "fusion_manifest.json",
    "payload": FUSION + "logged_event_llm_payloads.jsonl",
}
EVENT_FILES = {"warnings": "warning_episodes.csv", "errors": "sensor_reconstruction_errors.csv",
               "features": "selected_features_with_descriptions.csv"}


def read_csv(path: Path, source: str) -> list[dict[str, str]]:
    """合法的空告警表仍有表头。拒绝重复表头和不完整行。"""
    try:
        with path.open(encoding="utf-8-sig", newline="") as f:
            reader = csv.DictReader(f, strict=True)
            keys = reader.fieldnames
            require(bool(keys) and len(set(keys)) == len(keys), source, "invalid_header")
            if source == "warnings":
                require({"episode_start", "episode_end"} <= set(keys), source, "missing_field")
            rows = list(reader)
            require(all(None not in r and None not in r.values() for r in rows), source)
            return rows
    except FileNotFoundError:
        raise EvidenceError("file_not_found", source) from None
    except (OSError, UnicodeError, csv.Error):
        raise EvidenceError("read_error", source) from None


class Repository:
    """每次查询独立读取；批量审计可在同一个实例中复用索引。"""

    def __init__(self, root: Path = ROOT):
        self.root = root
        self.indexes = {}

    @cached_property
    def config(self) -> dict:
        try:
            data = json.loads((self.root / FILES["manifest"]).read_text(encoding="utf-8-sig"))
            return {k: number(data["configuration"][k], k)
                    for k in ("event_buffer_hours", "early_warning_lookback_days")}
        except FileNotFoundError:
            raise EvidenceError("file_not_found", "manifest") from None
        except (KeyError, TypeError, json.JSONDecodeError, OSError, UnicodeError):
            raise EvidenceError("invalid_config", "manifest") from None

    def index(self, source: str) -> dict:
        if source not in self.indexes:
            rows = read_csv(self.root / FILES[source], source)
            index = {}
            for row in rows:
                key = (field(row, "base_signal") if source == "dictionary"
                       else identifier(field(row, "event_id")))
                require(key not in index, source, "duplicate_id")
                index[key] = row
            self.indexes[source] = index
        return self.indexes[source]

    def row(self, source: str, event_id: str | int) -> dict:
        result = self.index(source).get(identifier(event_id))
        require(result is not None, source, "event_not_found")
        return result

    @cached_property
    def episodes(self) -> dict:
        groups = defaultdict(list)
        seen = set()
        for row in read_csv(self.root / FILES["episodes"], "episodes"):
            key = identifier(field(row, "source_id"))
            pair = (key, field(row, "episode_id"))
            require(pair not in seen, "episode_id", "duplicate_id")
            seen.add(pair)
            groups[key].append(row)
        return groups

    def describe(self, sensor: str) -> Record:
        require(isinstance(sensor, str), "sensor", "invalid_id")
        base = re.sub(r"_(avg|std|max|min)$", "", sensor.strip())
        row = self.index("dictionary").get(base)
        require(row is not None, "dictionary", "sensor_not_found")
        return {"base_signal": base, "physical_description": field(row, "description"),
                "unit": row.get("unit") or None, "statistics_type": field(row, "statistics_type"),
                "evidence_source": {"dictionary": FILES["dictionary"]}}

    def event(self, event_id: str | int) -> "Event":
        return Event(self, identifier(event_id))


class Event:
    """单个事件的白名单视图。只使用融合表中的既有判断。"""

    def __init__(self, repo: Repository, key: str):
        self.repo, self.key = repo, key
        self.sources = {"fusion": FILES["fusion"]}
        self.f = repo.row("fusion", key)
        self.start, self.end = interval(self.f, "metadata_start", "metadata_end")
        self.meta: Metadata = {
            "farm_id": field(self.f, "farm_id"), "asset_id": field(self.f, "cae_asset_id"),
            "event_id": key, "analysis_window": {"start": self.start.isoformat(),
                                                 "end": self.end.isoformat()},
        }

    def _row(self, name: str) -> dict:
        self.sources[name] = FILES[name]
        return self.repo.row(name, self.key)

    @cached_property
    def directory(self) -> Path:
        # 目录尾部含真实标签，只用于定位；对外始终返回通配定位符。
        paths = [p for p in (self.repo.root / CAE).glob(f"event_{self.key}_*") if p.is_dir()]
        require(bool(paths), "convae_directory", "file_not_found")
        require(len(paths) == 1, "convae_directory", "duplicate_id")
        return paths[0]

    def _table(self, name: str) -> list[dict]:
        filename = EVENT_FILES[name]
        self.sources[name] = CAE + f"event_{self.key}_*/" + filename
        return read_csv(self.directory / filename, name)

    def result(self, **sections: Record) -> Record:
        return {**self.meta, **sections, "evidence_source": self.sources.copy()}

    def offline(self) -> Record:
        row = self._row("offline")
        vote = number(field(row, "anomaly_vote_fraction"), "anomaly_vote_fraction", 1)
        require(stamp(row, "metadata_start") == self.start
                and status(row, "final_status") == status(self.f, "v2_final_status")
                and vote == number(field(self.f, "v2_vote_fraction"), "v2_vote_fraction", 1),
                "offline", "source_mismatch")
        require(field(row, "model") == field(self.f, "v2_model")
                and status(row, "predicted_label") == status(self.f, "v2_predicted_label")
                and count(row, "cv_prediction_count") == count(self.f, "v2_cv_prediction_count"),
                "offline", "source_mismatch")
        return {"model": field(row, "model"), "predicted_label": status(row, "predicted_label"),
                "final_status": status(row, "final_status"), "anomaly_vote_fraction": vote,
                "mean_anomaly_probability": number(field(row, "mean_anomaly_probability"), "probability", 1),
                "prediction_stability": field(row, "prediction_stability"),
                "cv_prediction_count": count(row, "cv_prediction_count"),
                "manual_review": flag(row, "manual_review")}

    def streaming(self) -> Record:
        row = self._row("evaluation")
        require(field(row, "farm_id") == self.meta["farm_id"]
                and interval(row, "metadata_start", "metadata_end") == (self.start, self.end),
                "evaluation", "source_mismatch")
        self.sources.update({k: FILES[k] for k in ("manifest", "episodes")})
        buffer = timedelta(hours=self.repo.config["event_buffer_hours"])
        require(len(self.repo.episodes.get(self.key, [])) == count(row, "event_episode_count"),
                "episode_count", "source_mismatch")
        for key in ("any_overlap_detected", "meaningful_detected", "operational_detected"):
            require(flag(row, key) == flag(self.f, "v5_" + key), key, "source_mismatch")
        related = []
        # source_id 标识数据文件。只用 metadata_event_id 会漏掉窗口外的关联片段。
        for item in self.repo.episodes.get(self.key, []):
            require(all(field(item, k) == self.meta[k] for k in ("asset_id", "farm_id")),
                    "episodes", "source_mismatch")
            a, b = interval(item, "start_time", "end_time")
            if b < self.start - buffer or a > self.end + buffer:
                continue
            relation = "pre_window" if b < self.start else "post_window" if a > self.end else "overlap"
            related.append({"episode_id": field(item, "episode_id"), "relation": relation,
                            "start_time": a.isoformat(), "end_time": b.isoformat(),
                            "max_alert_score": number(field(item, "max_alert_score"), "max_alert_score"),
                            "detector_families": field(item, "detector_families").split(";")})
        require(len(related) == count(self.f, "v5_related_episode_count"), "episodes", "source_mismatch")
        return {"streaming_pattern": field(self.f, "v5_streaming_pattern"),
                "any_overlap_detected": flag(self.f, "v5_any_overlap_detected"),
                "meaningful_detected": flag(self.f, "v5_meaningful_detected"),
                "operational_detected": flag(self.f, "v5_operational_detected"),
                "buffer_hours": self.repo.config["event_buffer_hours"],
                "full_replay_episode_count": count(row, "event_episode_count"),
                "related_episode_count": len(related), "episodes": related}

    @cached_property
    def warnings(self) -> Record:
        row = self._row("convae")
        require(field(row, "asset_id") == self.meta["asset_id"]
                and interval(row, "interval_start", "interval_end") == (self.start, self.end),
                "convae", "source_mismatch")
        self.sources["manifest"] = FILES["manifest"]
        days = self.repo.config["early_warning_lookback_days"]
        lower = self.start - timedelta(days=days)
        periods = []
        rows = self._table("warnings")
        require(len(rows) == count(row, "total_warning_episode_count"), "warnings", "source_mismatch")
        for item in rows:
            a, b = interval(item, "episode_start", "episode_end")
            if b >= lower and a < self.start:
                periods.append((max(a, lower), min(b, self.start)))
        detected = flag(self.f, "cae_pre_window_warning_detected")
        require(len(periods) == count(self.f, "cae_pre_window_episode_count")
                and bool(periods) == detected, "warnings", "source_mismatch")
        return {"lookback_days": days, "pre_window_warning_detected": detected,
                "evidence_available": flag(self.f, "cae_evidence_available"),
                "threshold": number(field(row, "threshold"), "threshold"),
                "earliest_lead_time_days": (number(field(self.f, "cae_earliest_lead_time_days"), "lead")
                                            if detected else None),
                "total_pre_window_warning_hours": number(field(self.f, "cae_total_pre_window_warning_hours"), "hours"),
                "episodes": [{"start": a.isoformat(), "end": b.isoformat()} for a, b in periods]}

    def sensors(self, top_k: int = 5) -> Record:
        """独立补充预警期重构误差排名，绝不写入历史融合结果。"""
        require(type(top_k) is int and 1 <= top_k <= 100, "top_k", "invalid_argument")
        periods = [interval(r, "start", "end") for r in self.warnings["episodes"]]
        features = {}
        for item in self._table("features"):
            name = field(item, "feature")
            require(bool(re.fullmatch(r"(sensor|wind_speed)_\d+_(avg|std)", name)), "feature")
            require(name not in features, "feature", "duplicate_id")
            features[name] = item
        require(len(features) == count(self.f, "cae_selected_feature_count"), "features", "source_mismatch")
        values = {name: [] for name in features}
        times = set()
        for r in self._table("errors"):
            t = stamp(r, "window_end")
            require(t not in times, "window_end", "duplicate_id")
            times.add(t)
            require(features.keys() <= r.keys(), "sensor_columns", "missing_field")
            if t < self.start and any(a <= t <= b for a, b in periods):
                for name in features:
                    values[name].append(number(field(r, name), "reconstruction_error"))
        require(len(times) == count(self._row("convae"), "test_windows")
                and (not periods or any(values.values())), "sensor_windows", "missing_data")
        ranking = []
        for name, errors in values.items():
            if errors:
                item = features[name]
                ranking.append({"feature": name, "physical_description": field(item, "physical_description"),
                                "unit": item.get("unit") or None, "supporting_window_count": len(errors),
                                "mean_reconstruction_error": sum(errors) / len(errors),
                                "maximum_reconstruction_error": max(errors)})
        ranking.sort(key=lambda r: r["mean_reconstruction_error"], reverse=True)
        return {"scope": "pre_window_warning_episodes", "top_sensors": ranking[:top_k]}

    def fusion(self) -> Record:
        return {"integrated_final_status": status(self.f, "integrated_final_status"),
                "three_source_relationship": field(self.f, "three_source_relationship"),
                "three_source_explanation": field(self.f, "three_source_explanation")}

    def evidence(self) -> EventEvidence:
        return self.result(offline_prediction=self.offline(), streaming_detection=self.streaming(),
                           early_warning=self.warnings, sensor_evidence=self.sensors(),
                           fusion_result=self.fusion())
