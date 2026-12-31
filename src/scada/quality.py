"""时间轴只属于单个文件。无插值、无前向填充、无跨文件拼接。"""
from collections import Counter
from datetime import timedelta
from math import isfinite
from .readers import timestamp
from .schema import STATE_NAMES


def value(s, wind=False):
    try:
        n = float(s)
        if isfinite(n) and (not wind or n>=0):
            return n
    except (TypeError,ValueError):
        pass
    return None


def iso(t):
    return t.isoformat()


def inspect(info, rows, schema):
    times = [timestamp(r[0]) for r in rows]
    steps = Counter(int((b-a).total_seconds()) for a,b in zip(times,times[1:]))
    step = steps.most_common(1)[0][0] if steps else None
    if not step or step < 1:
        raise ValueError("UNKNOWN_STEP")
    start, last = timestamp(info["start"]), timestamp(info["last"])
    if (last-start).total_seconds()/step > 1500000:
        raise ValueError("INVALID_RANGE")
    delta = timedelta(seconds=step)
    expected = int((last-start)/delta)+1
    # 无法对齐主频的偏格数据不挪到相邻时间格。
    points = sorted([*times, *(timestamp(k) for k in info["conflicts"])])
    off_grid = sum(bool((t-start)%delta) for t in points)
    gaps = []
    for a,b in zip(points, points[1:]):
        if b-a > delta and not (b-a)%delta:
            gaps.append(dict(start=iso(a+delta), end=iso(b), missing=int((b-a)/delta)-1))
    raw_codes, validity, parts = Counter(), Counter(), {}
    streak, forecast = 0, False
    previous = None
    for (ts,s,w,p,part,_,_), t in zip(rows,times):
        raw_codes[s if s.isascii() and s.isdigit() else "unknown"]+=1
        if part in {"train","prediction","test"}:
            key = "train" if part=="train" else "evaluation"
            r = parts.setdefault(key,dict(start=ts,rows=0))
            r["rows"] += 1
            r["end"] = iso(t+delta)
        for name,raw in (("wind",w), ("power",p), ("status",s)):
            if not raw.strip():
                validity[name+"_missing"]+=1
            elif (raw not in STATE_NAMES if name=="status" else value(raw,name=="wind") is None):
                validity[name+"_invalid"]+=1
        if value(p) is not None:
            streak = streak+1 if previous is not None and t-previous==delta else 1
            forecast |= streak >= 150 and part in {"prediction","test"}
            previous = t
    missing = info["missing_columns"]
    reasons = []
    if not schema["status_verified"]:
        reasons.append("STATUS_UNVERIFIED")
    if not schema["wind_verified"] or not schema["power_verified"]:
        reasons.append("SIGNAL_UNVERIFIED")
    if any(k in missing for k in [schema["wind"],schema["power"],"status_type_id"]):
        reasons.append("MISSING_SIGNAL")
    if step!=600 or off_grid:
        reasons.append("UNSUPPORTED_GRID")
    if not parts.get("train"):
        reasons.append("NO_TRAIN_SPLIT")
    return dict(step_seconds=step,expected=expected, off_grid=off_grid, gaps=gaps,
                missing_rows=sum(g["missing"] for g in gaps), unknown_tail=True,
                boundary_note="仅首末观测之间可数，末条之后无已知终点，不补尾部。",
                validity=dict(validity),status_counts=dict(raw_codes), splits=parts,
                status_verified=schema["status_verified"] and "status_type_id" not in missing,
                power_ready=not reasons, reason_codes=reasons,
                forecast_data=bool(forecast and parts.get("train") and step==600 and not off_grid and schema["power_verified"]))
