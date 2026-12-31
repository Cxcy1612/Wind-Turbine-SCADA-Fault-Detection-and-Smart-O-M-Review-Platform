"""M3. 单文件模型与盲预测。模型只接收训练前缀，交互推断只接收结束于 T 的小窗口。
时间戳按文件内十分钟格标签处理，约定该格完成时才可用。现场到达延迟未知。
"""
from datetime import timedelta
import os
from pathlib import Path
from uuid import uuid4

import numpy as np

from .quality import value
from .readers import digest, timestamp, read_projection
from .schema import SCALE

HORIZONS = (10, 30, 60)
STEP = timedelta(minutes=10)
WINDOW = 144
LAGS = (0, 1, 3, 6, 12, 36, 72, 143)
ROLL = (6, 18, 36, 144)
ALPHA = 1.0
MIN_TRAIN = 144
FEATURES = [f"lag_{n}" for n in LAGS] + [f"{op}_{n}" for n in ROLL for op in ("mean","sd")] + ["delta_1","delta_6"]
POLICY = dict(algorithm="ridge-direct-v1", alpha=ALPHA, min_train=MIN_TRAIN, features=FEATURES,
              horizons=list(HORIZONS), window=WINDOW, standardize="train_only_ddof0",
              calibration="last_20pct_development_grid_diagnostic_only", candidates="all_evaluation_grid",
              availability="completed_grid", numpy=np.__version__)
VERSION = digest([POLICY, Path(__file__).read_text("utf8")])


def at(plan, index):
    return (timestamp(plan["start"]) + int(index)*STEP).isoformat()


def position(plan, text):
    delta = timestamp(text) - timestamp(plan["start"])
    if delta % STEP or not 0 <= delta // STEP < plan["length"]:
        raise ValueError("INVALID_RANGE")
    return delta // STEP


def plan_for(d):
    """不以样本是否可评分决定候选。分割在任务提交时固定，索引均为左闭右开。"""
    schema = d["schema"]
    n = (timestamp(d["last"])-timestamp(d["start"])) // STEP + 1
    reason = None
    if not schema["power_verified"] or schema["power"] not in d["signals"]:
        reason = "POWER_UNVERIFIED"
    elif not schema["ten_minute_period"] or d["step_seconds"] != 600 or d["off_grid"]:
        reason = "UNSUPPORTED_GRID"
    elif d["bad_width"] or d["invalid_time"]:
        reason = "INVALID_AXIS"
    train = d["splits"].get("train")
    test = d["splits"].get("evaluation")
    source = bool(train and test and train["end"] <= test["start"] and train["start"] == d["start"])
    # 缺少可信标记时回退至固定 80% 开发段。仅使用预注册的时间轴边界。
    boundary = (timestamp(test["start"])-timestamp(d["start"])) // STEP if source else n*4//5
    p = dict(start=d["start"], length=n, train_stop=boundary*4//5, eval_start=boundary,
             split="train_test" if source else "chronological_80", reason=reason)
    p.update(train_cutoff=at(p,p["train_stop"]-1), calibration_cutoff=at(p,boundary-1),
             evaluation_start=at(p,boundary), end=at(p,n))
    return p


def scope_for(d):
    return {**{k:d[k] for k in ("farm_id","asset_id","dataset_id","event_id","data_version")},
            "power":d["schema"]["power"], "unit":SCALE}


def scope_for_spec(spec):
    return {k:spec[k] for k in ("farm_id","asset_id","dataset_id","event_id","data_version","power","unit")}


def tape_path(cache, scope, plan):
    return cache / "m3-power" / (digest([scope, plan, VERSION]) + ".npy")


def prepare(d, cache, plan):
    """后台数据准备。仅保留功率及缺测类别。交互查询通过 mmap 按边界读取，不解压整表。
    0=观测（含真实零），1=没有时间行，2=缺测/非有限数，3=同刻冲突。
    """
    if plan["reason"]:
        raise ValueError(plan["reason"])
    target = tape_path(cache,scope_for(d),plan)
    target.parent.mkdir(parents=True,exist_ok=True)
    if not target.is_file():
        tape = np.empty(plan["length"], dtype=[("power","<f8"), ("reason","u1")])
        tape["power"].fill(np.nan)
        tape["reason"].fill(1)
        origin = timestamp(plan["start"])
        for ts,_,_,raw,mark,*_ in read_projection(d,cache):
            i = (timestamp(ts)-origin)//STEP
            if plan["split"]=="train_test" and mark not in (
                    ("train",) if i < plan["eval_start"] else ("prediction","test")):
                raise ValueError("INVALID_SPLIT")
            y = value(raw)
            tape[i] = (np.nan,2) if y is None else (y,0)
        for ts in d["conflicts"]:
            tape[position(plan,ts)] = (np.nan,3)
        tmp = target.with_name(uuid4().hex + ".tmp")
        with tmp.open("xb") as f:
            np.save(f,tape,allow_pickle=False)
        os.replace(tmp,target)
    return open_tape(cache,scope_for(d),plan)


def open_tape(cache, scope, plan):
    tape = np.load(tape_path(cache,scope,plan), mmap_mode="r", allow_pickle=False)
    if len(tape)!=plan["length"]:
        raise ValueError("SOURCE_CHANGED")
    return tape


def features(history, start=0):
    """每行仅从过去 144 格构造，缺失窗口整行不可用。切片时保留分界之前已发生的观测。"""
    a = np.asarray(history, dtype=np.float64)
    if not 0 <= start <= len(a):
        raise ValueError("INVALID_RANGE")
    result = np.full((len(a)-start,len(FEATURES)),np.nan)
    first = max(start,WINDOW-1)
    if first>=len(a):
        return result
    windows = np.lib.stride_tricks.sliding_window_view(a[first-WINDOW+1:],WINDOW)
    valid = np.isfinite(windows).all(axis=1)
    w = windows[valid]
    cols = [w[:,-1-k] for k in LAGS]
    for k in ROLL:
        part = w[:,-k:]
        cols.extend([part.mean(axis=1), part.std(axis=1)])
    cols.extend([w[:,-1]-w[:,-2], w[:,-1]-w[:,-7]])
    result[first-start:][valid] = np.column_stack(cols)
    return result


def train_models(prefix, plan):
    """直接求解 Ridge 正规方程。截距不惩罚。三个时距各自选择训练段内的标签、拟合变换。"""
    y = np.asarray(prefix,dtype=np.float64)
    if len(y)!=plan["train_stop"]:
        raise ValueError("TRAIN_CUTOFF")
    x = features(y)
    fitted = {}
    for h in HORIZONS:
        k = h//10
        mask = np.isfinite(x[:-k,0]) & np.isfinite(y[k:])
        a,b = x[:-k][mask], y[k:][mask]
        rec = dict(n=len(b), boundary_dropped=min(k,len(y)), last_label=None, params=None)
        if len(b):
            rec["last_label"] = at(plan,np.flatnonzero(mask)[-1]+k)
        if len(b)>=MIN_TRAIN:
            center, scale = a.mean(axis=0), a.std(axis=0)
            scale[scale==0] = 1
            z = (a-center)/scale
            intercept = float(b.mean())
            gram = np.einsum("ij,ik->jk",z,z)
            rhs = np.einsum("ij,i->j",z,b-intercept)
            beta = np.linalg.solve(gram+ALPHA*np.eye(z.shape[1]),rhs)
            rec["params"] = dict(center=center.tolist(), scale=scale.tolist(), coef=beta.tolist(), bias=intercept)
        fitted[str(h)] = rec
    model = dict(fits=fitted, train_cutoff=plan["train_cutoff"], algorithm=VERSION)
    return dict(**model, model_version=digest(model))


def infer(x, params):
    if params is None:
        return np.full(len(x),np.nan)
    z = (x-params["center"])/params["scale"]
    return np.einsum("ij,j->i",z,params["coef"]) + params["bias"]


def history_window(tape, plan, cutoff):
    i = position(plan,cutoff)
    lo = max(0,i-WINDOW+1)
    # 唯一的切片上界。不要将 tape、完整文件、状态或事后档案传入 forecast_power。
    past = tape["power"][lo:i+1].copy()
    return dict(t=at(plan,i), start=at(plan,lo), observed=int(np.isfinite(past).sum()),
                values=[float(x) if np.isfinite(x) else None for x in past])


def forecast_power(history, model):
    """冻结接口只认识可见窗口、已经具备可用时间的权重。无未来实测或可评分标识。"""
    y = np.asarray(history["values"],dtype=float)
    cutoff = timestamp(history["t"])
    if not 0<len(y)<=WINDOW or cutoff-timestamp(history["start"])!=(len(y)-1)*STEP:
        raise ValueError("INVALID_RANGE")
    if not np.isfinite(y[-1]):
        raise ValueError("T_UNOBSERVED")
    allowed = bool(model and model["train_cutoff"]<=history["t"])
    x = features(y)[-1:]
    rows = []
    for h in HORIZONS:
        params = model["fits"][str(h)]["params"] if allowed else None
        reason = ("历史不足或窗口缺测" if not np.isfinite(x[0,0]) else
                  "尚未到训练截止" if not allowed else "训练样本不足" if not params else None)
        rows.append(dict(horizon=h,target=(cutoff+STEP*(h//10)).isoformat(),baseline=float(y[-1]),
                         ridge=None if reason else float(infer(x,params)[0]), reason=reason))
    return dict(points=rows, input_version=digest(history), model_version=model["model_version"] if allowed else None,
                train_cutoff=model["train_cutoff"] if allowed else None,
                calibration_cutoff=None, calibration_used=False,
                explanation=f"截至 {history['t'].replace('T',' ')}，输入窗口有 {history['observed']} 个观测。"
                "持久性沿用最后功率。Ridge 仅使用连续 144 格历史功率，分时距拟合。未使用状态、故障结论或未来测点。")


def reveal_forecast_actuals(tape, plan, points):
    """只能使用已冻结的目标格。目标格缺失时不改指向，也不写回预测。"""
    rows = []
    for p in points:
        i = (timestamp(p["target"])-timestamp(plan["start"]))//STEP
        reason = 4 if i>=len(tape) else int(tape[i]["reason"])
        y = None if reason else float(tape[i]["power"])
        row = dict(horizon=p["horizon"], target=p["target"], actual=y,
                   reason=[None,"缺少采样格","功率无效","同刻冲突","超出记录末尾"][reason])
        for key in ("baseline","ridge"):
            row[key+"_ae"] = None if y is None or p[key] is None else abs(p[key]-y)
        rows.append(row)
    return rows
