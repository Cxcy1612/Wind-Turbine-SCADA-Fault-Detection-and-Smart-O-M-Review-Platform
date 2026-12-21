"""可选的原始数据核验。仅抽查首尾行和表头，绝不向检索库导入事件记录。"""
import csv
import json
from collections import Counter
from datetime import datetime
from pathlib import Path

from src.evidence.repository import Repository
from src.paths import CARE_ROOT
from src.knowledge.loaders import load_sensors


def boundaries(path: Path) -> tuple[list[str], list[str], list[str]]:
    """原始 SCADA 行为分号分隔的数值列。只读取首部和尾部，避免整表加载。"""
    with path.open("rb") as f:
        header = f.readline().decode("utf-8-sig").rstrip().split(";")
        first = f.readline().decode().rstrip().split(";")
        size = f.seek(0, 2)
        f.seek(max(0, size - 131072))
        last = f.read().rstrip().splitlines()[-1].decode().split(";")
    if not header or len(header) != len(first) or len(header) != len(last):
        raise ValueError("首尾行字段数量不匹配")
    return header, first, last


def read_metadata(path: Path) -> list[dict]:
    """原始元数据为分号分隔，与 Phase 1 结果 CSV 的逗号分隔不同。"""
    with path.open(encoding="utf-8-sig", newline="") as stream:
        return list(csv.DictReader(stream, delimiter=";"))


def audit_raw(base: Path = CARE_ROOT) -> dict:
    repo = Repository()
    snapshots = repo.index("convae")
    dictionary = {d.sensor_id: d.title for d in load_sensors()}
    farms = {}
    for farm in "ABC":
        directory = base / f"Wind Farm {farm}"
        files = {f.stem: f for f in (directory / "datasets").glob("*.csv")}
        info = directory / "event_info.csv"
        features = directory / "feature_description.csv"
        summary = {"datasets": len(files), "event_info": info.is_file(),
                   "feature_description": features.is_file()}
        farms[farm] = summary
        if features.is_file():
            rows = read_metadata(features)
            summary["description_rows"] = len(rows)
            if farm == "C":
                summary["matching_descriptions"] = sum(
                    dictionary.get(r["sensor_name"]) == r["description"].strip() for r in rows)
        if info.is_file():
            rows = read_metadata(info)
            summary["event_rows"] = len(rows)
            summary["event_file_ids_match"] = {r["event_id"] for r in rows} == set(files)
            if farm == "C":
                summary["event_boundaries_match"] = sum(
                    r["event_id"] in snapshots and all(
                        datetime.fromisoformat(r["event_" + k]) ==
                        datetime.fromisoformat(snapshots[r["event_id"]]["interval_" + k])
                        for k in ("start", "end")) for r in rows)
        if farm != "C":
            continue
        summary["missing_snapshot_files"] = sorted(set(snapshots) - set(files), key=int)
        summary["extra_files"] = sorted(set(files) - set(snapshots))
        counts = Counter()
        for key in files.keys() & snapshots.keys():
            row = snapshots[key]
            try:
                header, first, last = boundaries(files[key])
                aid, t = header.index("asset_id"), header.index("time_stamp")
                a, b = (datetime.fromisoformat(v[t]) for v in (first, last))
                x, y = (datetime.fromisoformat(row[k]) for k in ("data_start", "data_end"))
                bases = {name.rsplit("_", 1)[0] for name in header
                         if name.endswith(("_avg", "_std", "_max", "_min"))}
                counts["checked"] += 1
                counts["matching_assets"] += first[aid] == last[aid] == row["asset_id"]
                counts["matching_238_base_ids"] += bases == set(dictionary)
                counts["matching_time_bounds"] += (a, b) == (x, y)
                counts["matching_duration"] += b - a == y - x
            except (OSError, ValueError, IndexError):
                counts["unreadable"] += 1
        summary["boundary_check"] = dict(counts)
    return farms


if __name__ == "__main__":
    print(json.dumps(audit_raw(), ensure_ascii=False, indent=2))
