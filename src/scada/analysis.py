"""同文件、同风速、历史复盘。所有比较、图层与导出共享逐格底表。"""
from collections import Counter, defaultdict
from dataclasses import dataclass, asdict
from datetime import timedelta
import math

from .quality import value, timestamp, iso
from .schema import STATE_NAMES, SCALE, VERSION

@dataclass(frozen=True)
class Rules:
    bin_width: float = 0.5
    min_samples: int = 30
    min_reference: float = 0.01
    min_total: float = 0.01
    consecutive: int = 6

    def __post_init__(self):
        if (not all(math.isfinite(x) for x in (self.bin_width,self.min_reference,self.min_total))
                or self.bin_width<=0 or min(self.min_samples,self.consecutive)<1
                or min(self.min_reference,self.min_total)<0):
            raise ValueError("INVALID_RULES")

DEFAULT = Rules()

def _percentile(values, q):
    # 线性分位数，秩 (n−1)q；只在同箱排序值间插值，不补时序、不补风速箱。
    i = (len(values)-1)*q
    return values[int(i)] + (i-int(i))*(values[math.ceil(i)]-values[int(i)])


def build_power_curve(dataset, rows, start, rules=DEFAULT, reference_start=None, reference_end=None):
    left, right = reference_start or dataset["start"], reference_end or start
    explicit = reference_start is not None and reference_end is not None
    if bool(reference_start)!=bool(reference_end) or not dataset["start"]<=left<=right<=start:
        raise ValueError("REFERENCE_OVERLAP")
    reasons = [x for x in dataset["reason_codes"] if x!="NO_COMPARABLE_POINTS" and
               not (explicit and x=="NO_TRAIN_SPLIT")]
    groups = defaultdict(list)
    n = 0
    if not reasons:
        for ts,s,w,p,split,*_ in rows:
            if ts>=right:
                break
            if ts<left or s!="0" or (split!="train" and (not explicit or "train" in dataset["splits"])):
                continue
            wind, power = value(w,True), value(p)
            if wind is not None and power is not None:
                groups[math.floor(wind/rules.bin_width)].append(power)
                n+=1
    bins = {}
    for i,vals in sorted(groups.items()):
        vals.sort()
        low,mid,high = ([_percentile(vals,q) for q in (.1,.5,.9)]
                        if len(vals)>=rules.min_samples else [None]*3)
        bins[i] = dict(index=i,left=i*rules.bin_width,right=(i+1)*rules.bin_width,
                       samples=len(vals),p10=low,p50=mid,p90=high)
    valid = sum(b["p50"] is not None for b in bins.values())
    return dict(start=left,end=right,source="train" if "train" in dataset["splits"] else "指定历史段",
                samples=n,valid_bins=valid,bins=bins,quantile="linear (n-1)q",
                reason_codes=reasons or ([] if valid else ["INSUFFICIENT_REFERENCE"]))


def summarize_operating_states(dataset,rows,start,end):
    a,b=timestamp(start),timestamp(end)
    origin=timestamp(dataset["start"])
    delta=timedelta(seconds=dataset["step_seconds"])
    if not origin<=a<b<=timestamp(dataset["last"])+delta or (a-origin)%delta or (b-origin)%delta:
        raise ValueError("INVALID_RANGE")
    if dataset["off_grid"]:
        raise ValueError("UNSUPPORTED_GRID")
    index={r[0]:r for r in rows if start<=r[0]<end}
    conflict=set(dataset["conflicts"])
    states, grid=Counter(), []
    names={**(STATE_NAMES if dataset["status_verified"] else {}),
           "missing":"缺行","conflict":"冲突隔离","unknown":"状态未知"}
    for i in range((b-a)//delta):
        t=a+delta*i
        key=iso(t)
        record=index.get(key)
        _,s,w,p,split,row_id,line=record or (key,"","","","","",None)
        if not record:
            state="conflict" if key in conflict else "missing"
        elif not dataset["status_verified"] and s.isascii() and s.isdigit() and len(s)<8:
            state="raw_"+s
            names[state]="原码 "+s
        else:
            state=s if s in STATE_NAMES and dataset["status_verified"] else "unknown"
        states[state]+=1
        grid.append(dict(time=key,relative_minutes=int((t-origin).total_seconds()/60),line=line,
                         row_id=row_id if row_id.isdigit() else None,split=split if split in ("train","test","prediction") else None,
                         state=state, status_raw=s, wind_raw=w, power_raw=p, wind=value(w,True), power=value(p)))
    account=[dict(code=k,label=title,count=states[k],share=states[k]/len(grid))
             for k,title in names.items() if states[k] or k in STATE_NAMES]
    return grid,account


def low_runs(grid, rules=DEFAULT, period_known=True):
    # 对完整时间格做游程统计，未命中（包括缺测或未匹配）强制结束当前片段。
    windows, start = [], None
    for i in range(len(grid)+1):
        if i<len(grid) and grid[i]["below"]:
            if start is None:
                start=i
            continue
        if start is not None and i-start>=rules.consecutive:
            n=i-start
            windows.append(dict(index=len(windows), first=start, stop=i, samples=n, start=grid[start]["time"],
                                last=grid[i-1]["time"],end=iso(timestamp(grid[i-1]["time"])+timedelta(minutes=10)),
                                span_minutes=(n-1)*10, coverage_minutes=n*10 if period_known else None))
        start=None
    return windows


def analyze_power_gap(dataset, grid, states, curve, rules=DEFAULT):
    excluded = Counter()
    refs, gaps = [], []
    base = matched = 0
    for point in grid:
        w,p,state=point["wind"],point["power"],point["state"]
        i = math.floor(w/rules.bin_width) if w is not None else None
        c=curve["bins"].get(i)
        point.update(bin_index=i, p10=c and c["p10"], reference=c and c["p50"], p90=c and c["p90"],
                     gap=None,below=False,reason=None)
        if state!="0":
            reason="state_"+state
        elif w is None or p is None:
            reason="invalid_wind" if w is None else "invalid_power"
        else:
            base+=1
            if c is None or c["p50"] is None:
                reason="insufficient_bin"
            else:
                matched+=1
                if c["p50"]<=rules.min_reference:
                    reason="near_zero"
                else:
                    point["gap"]=c["p50"]-p
                    point["below"]=p<c["p10"]
                    gaps.append(point["gap"])
                    refs.append(c["p50"])
                    continue
        point["reason"]=reason
        excluded[reason]+=1
    denom = math.fsum(refs)
    gap = 100*math.fsum(gaps)/denom if denom>rules.min_total else None
    windows = low_runs(grid,rules,dataset["schema"]["ten_minute_period"])
    reasons = list(curve["reason_codes"])
    if not refs:
        reasons.append("NO_COMPARABLE_POINTS")
    elif gap is None:
        reasons.append("SMALL_DENOMINATOR")
    if not dataset["status_verified"] and "STATUS_UNVERIFIED" not in reasons:
        reasons.append("STATUS_UNVERIFIED")
    return dict(availability="partial" if reasons else "available",reason_codes=reasons,
                unit=dict(power=SCALE,wind=dataset["schema"]["wind_unit"],relative_gap="%"),
                values=dict(relative_gap=gap,reference_sum=denom if refs else None,
                            deficit_sum=math.fsum(gaps) if refs else None,windows=windows,states=states),
                counts=dict(expected=len(grid), valid_state0=base, matched=matched, comparable=len(refs),
                            valid_bins=curve["valid_bins"], excluded=dict(excluded)),
                coverage=len(refs)/base if base else None,
                limitations=["历史对比只适用于本文件，不能确认故障或经济损失。","缺测不能证明停机，状态码不能证明健康或弃风。"],
                parameters={**asdict(rules),"algorithm":VERSION}, reference=curve)


def calculate(dataset, rows, start, end, rules=DEFAULT, reference_start=None, reference_end=None):
    grid,states=summarize_operating_states(dataset,rows,start,end)
    curve=build_power_curve(dataset,rows,start,rules,reference_start,reference_end)
    return analyze_power_gap(dataset,grid,states,curve,rules),grid
