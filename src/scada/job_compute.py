"""跨进程边界只传单文件元数据，返回可校验的摘要。计算与 M1 共用同一套实现。"""
from pathlib import Path
from time import perf_counter

from .analysis import Rules, calculate
from .readers import read_projection, digest
from .schema import VERSION

# 变更计算实现，即使忘记手工调整版本号也会失效。
ALGORITHM = VERSION + "-" + digest([Path(__file__).with_name(name).read_text("utf8") for name in
    ("analysis.py", "schema.py", "quality.py", "readers.py", "job_compute.py")])[:16]


def describe(d, params, algorithm):
    return dict(dataset_id=d["dataset_id"], farm_id=d["farm_id"], asset_id=d["asset_id"],
                event_id=d["event_id"], data_version=d["data_version"], algorithm=algorithm,
                start=params["start"] or d["default_start"], end=params["end"] or d["default_end"],
                reference_start=params["reference_start"], reference_end=params["reference_end"],
                rules=params["rules"], mode="history", as_of=None, tool="analyze_power_gap")


def compute_file(d, cache, spec):
    started = perf_counter()
    if d["data_version"] != spec["data_version"] or d["dataset_id"] != spec["dataset_id"]:
        raise ValueError("SOURCE_CHANGED")
    result, _ = calculate(d, read_projection(d, cache), spec["start"], spec["end"],
                          Rules(**spec["rules"]), spec["reference_start"], spec["reference_end"])
    values = result["values"]
    summary = dict(scope=spec, availability=result["availability"], reason_codes=result["reason_codes"],
                   counts=result["counts"], coverage=result["coverage"], relative_gap=values["relative_gap"],
                   windows=len(values["windows"]), reference_sum=values["reference_sum"],
                   deficit_sum=values["deficit_sum"], unit=result["unit"], limitations=result["limitations"])
    return summary, (perf_counter() - started) * 1000
