"""Phase 0 只读审计。运行 python audit_evidence.py，输出汇总，不打印原始标签。"""
import json
import sys
from collections import Counter
from datetime import timedelta
from importlib import metadata
from pathlib import PureWindowsPath

from src.evidence.repository import CAE, FILES, ROOT, Repository
from src.evidence.validators import check_public, identifier, interval, require, stamp


def normalized(text: str) -> str:
    """忽略大小写及空白差异，筛查完整事后描述被复制进文本的情况。"""
    return " ".join(text.casefold().split())


def audit() -> dict:
    repo = Repository()
    config = json.loads((ROOT / CAE / "run_config.json").read_text(encoding="utf-8-sig"))
    manifest = json.loads((ROOT / FILES["manifest"]).read_text(encoding="utf-8-sig"))
    versions = {}
    requirements = (ROOT / "requirements.txt").read_text(encoding="utf-8-sig").splitlines()
    for dep in [line.split(">=")[0] for line in requirements if line.strip()] + ["tensorflow", "openai"]:
        try:
            versions[dep] = metadata.version(dep)
        except metadata.PackageNotFoundError:
            versions[dep] = None

    payloads = {}
    with (ROOT / FILES["payload"]).open(encoding="utf-8-sig") as f:
        for line in f:
            payload = json.loads(line)
            check_public(payload)
            key = identifier(payload["analysis_window"]["event_id"])
            require(key not in payloads, "payload", "duplicate_id")
            payloads[key] = payload

    ids = set(repo.index("fusion"))
    for name in ("offline", "evaluation", "convae"):
        require(ids == set(repo.index(name)), name, "id_mismatch")
    require(ids == set(payloads) and set(repo.episodes) <= ids, "payload/episodes", "id_mismatch")
    # 真实描述只留在独立审计进程中，不进入证据结构、异常消息或审计摘要。
    descriptions = {normalized(row["event_description"])
                    for source in ("convae", "evaluation")
                    for row in repo.index(source).values() if row["event_description"].strip()}
    counts, statuses, exclusions = Counter(), Counter(), Counter()
    for key in sorted(ids, key=int):
        event = repo.event(key)
        d = event.evidence()
        p = payloads[key]
        check_public(d)
        texts = normalized(json.dumps([d, p], ensure_ascii=False, allow_nan=False))
        for description in descriptions:
            escaped = json.dumps(description, ensure_ascii=False)[1:-1]
            require(escaped not in texts, "event_description_copy", "unsafe_output")
        require(p["analysis_window"] == {"event_id": key, "farm_id": d["farm_id"], **d["analysis_window"]}
                and p["offline_v2"]["final_status"] == d["offline_prediction"]["final_status"]
                and p["streaming_v5"]["related_episode_count"] == d["streaming_detection"]["related_episode_count"]
                and p["early_warning_cae"]["pre_window_warning_detected"] == d["early_warning"]["pre_window_warning_detected"]
                and p["deterministic_synthesis"]["final_status"] == d["fusion_result"]["integrated_final_status"]
                and p["deterministic_synthesis"]["three_source_relationship"] == d["fusion_result"]["three_source_relationship"],
                "payload", "source_mismatch")
        counts["checked"] += 1
        counts["pre_warnings"] += d["early_warning"]["pre_window_warning_detected"]
        counts["with_sensor_ranking"] += bool(d["sensor_evidence"]["top_sensors"])
        counts["empty_payload_signals"] += not p["early_warning_cae"]["main_signal_evidence"]
        counts["related_episodes"] += len(d["streaming_detection"]["episodes"])
        statuses[d["fusion_result"]["integrated_final_status"]] += 1

        # 仅审计使用切分参数，禁止把它们带入诊断工具。按半开区间判定时间重叠。
        row = repo.row("convae", key)
        exclusions[row["pre_exclusion_days"]] += 1
        a, b = interval(row, "normal_validation_start", "normal_validation_end")
        lower = max(stamp(row, "data_start"), event.start - timedelta(days=config["test_lookback_days"]))
        counts["validation_overlap"] += max(a, lower) < min(b, event.start)
        counts["training_overlap"] += stamp(row, "normal_training_end") > lower

    legacy = [PureWindowsPath(s) for s in manifest["inputs"].values()]
    return {"python": sys.version.split()[0], "packages": versions,
            "raw_files": sum(p.is_file() for p in (ROOT / "data/raw").rglob("*")),
            "fusion_inputs": len(legacy), "absolute_inputs": sum(p.is_absolute() for p in legacy),
            "missing_original_inputs": sum(not (ROOT / str(p)).exists() for p in legacy),
            "distinct_descriptions_checked": len(descriptions),
            "counts": dict(counts), "payloads": len(payloads), "statuses": dict(statuses),
            "episodes": sum(map(len, repo.episodes.values())),
            "exclusions_days": dict(exclusions), "lookback_days": config["test_lookback_days"]}


if __name__ == "__main__":
    print(json.dumps(audit(), indent=2, ensure_ascii=False))
