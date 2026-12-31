"""仅在 M5 实验区训练同期测点 Ridge。遮挡、冻结、独立评分三个阶段单向传递。"""
from hashlib import sha256
from pathlib import Path
from time import perf_counter_ns
import numpy as np

from . import m5_scoring as scoring
from .forecast import ALPHA, MIN_TRAIN, infer, VERSION as RIDGE
from .m5_data import project, mapping, TARGETS, PROJECTION
from .readers import digest

SEED=20261230
MODES={"scatter":1,"hour":6,"day":144,"channel":None}
VERSION=digest([PROJECTION,RIDGE,Path(__file__).read_text("utf8"),Path(scoring.__file__).read_text("utf8")])
INPUTS=("power","wind","ambient","rotor","vibration")


def fit(x,y):
    ok=np.isfinite(x).all(axis=1)&np.isfinite(y)
    a,b=x[ok],y[ok]
    if len(b)<MIN_TRAIN:
        return None
    center,scale=a.mean(axis=0),a.std(axis=0)
    scale[scale==0]=1
    z=(a-center)/scale
    bias=float(b.mean())
    beta=np.linalg.solve(z.T@z+ALPHA*np.eye(z.shape[1]),z.T@(b-bias))
    return dict(n=len(b),center=center.tolist(),scale=scale.tolist(),coef=beta.tolist(),bias=bias)


def inputs(fields):
    # 正向白名单只含不同物理量。不扫描其他 sensor_*，也不接收同源别名或目标派生量。
    cols=[k for k in INPUTS if fields.get(k,{}).get("verified") and fields[k]["present"]]
    target=fields["target"]
    if not target["verified"] or not target["present"] or cols[:2]!=["power","wind"] or len(cols)<3:
        raise ValueError("UNVERIFIED_FIELDS")
    if any(fields[k]["field"].rsplit("_",1)[0]==target["field"].rsplit("_",1)[0] for k in cols):
        raise ValueError("TARGET_ALIAS")
    return cols


def masks(complete,step,seed):
    """只用完整性布尔量决定遮挡位置。分块从连续有效段内取不重叠窗口，块间至少留一格。"""
    if step is None:
        return np.arange(len(complete)),int(len(complete)>0)
    rng=np.random.default_rng(seed)
    possible=np.flatnonzero(np.convolve(complete.astype(int),np.ones(step+1,int),"valid")==step+1)+1 if len(complete)>step else []
    used=np.zeros(len(complete),bool)
    limit=max(1,len(complete)//10) if step==1 else 12 if step==6 else 4
    blocks=0
    for start in rng.permutation(possible):
        if not used[start-1:start+step+1].any():
            used[start:start+step]=True
            blocks+=1
            if blocks==limit:
                break
    return np.flatnonzero(used),blocks


def predict(x,median,fits,visible=None):
    """无任何输入的格连基线也拒绝。整通道模式根本不传入目标历史。"""
    empty=~np.isfinite(x).any(axis=1)
    def hold():
        # 只传入各块前最后一个可见观测，遮挡内的真实变化不会更新前值。
        return visible.copy()
    functions={"median":lambda:np.full(len(x),median),
               "pair":lambda:infer(x[:,:2],fits["pair"]),"multi":lambda:infer(x,fits["multi"])}
    if visible is not None:
        functions["hold"]=hold
    values,cost={},{}
    for k,fn in functions.items():
        t=perf_counter_ns()
        pred=fn()
        pred[empty]=np.nan
        cost[k]=(perf_counter_ns()-t)/1000/len(x) if len(x) else None
        values[k]=pred
    return values,cost


def simulate(x,y,step,seed,median,fits):
    # 值防火墙：先定索引；前值单独提取块起点之前的格，绝不切出块内目标作为输入。
    if step is None:
        # 整通道推理没有目标参数，连目标的缺失情况也不能参与选格。
        ix,blocks=np.arange(len(x)),int(len(x)>0)
    else:
        valid=np.isfinite(y)&np.isfinite(x).all(axis=1)
        ix,blocks=masks(valid,step,seed)
    previous=None
    if step is not None:
        previous=np.repeat(y[ix[::step]-1],step)
    preds,us=predict(x[ix],median,fits,previous)
    return ix,blocks,preds,us


def freeze(a,cols,plan):
    y=a["target"]
    x=np.column_stack([a[k] for k in cols])
    t,e=plan["train_stop"],plan["eval_start"]
    if not 0<t<e<len(y):
        raise ValueError("INVALID_SPLIT")
    train=y[:t]
    if np.isfinite(train).sum()<MIN_TRAIN:
        raise ValueError("INSUFFICIENT_TRAIN")
    median=float(np.nanmedian(train))
    fits={"pair":fit(x[:t,:2],train),"multi":fit(x[:t],train)}
    model=dict(features=cols,median=median,fits=fits,seed=SEED,version=VERSION,alpha=ALPHA,plan=plan,
               seeds={mode:dict(calibration=SEED+j,test=SEED+100+j) for j,mode in enumerate(MODES)})
    out,timings={},{}
    for j,(mode,step) in enumerate(MODES.items()):
        ci,_,cal,_=simulate(x[t:e],None if step is None else y[t:e],step,SEED+j,median,fits)
        radius,n={},{}
        for k,v in cal.items():
            residual=np.abs(y[t+ci]-v)
            residual=residual[np.isfinite(residual)]
            n[k]=len(residual)
            radius[k]=float(np.quantile(residual,.9,method="higher")) if n[k]>=30 else None
        ix,blocks,pred,timings[mode]=simulate(x[e:],None if step is None else y[e:],step,SEED+100+j,median,fits)
        out[mode]=dict(index=(ix+e).tolist(),blocks=blocks,calibration_n=n,radius=radius,
                       estimates={k:scoring.values(v) for k,v in pred.items()},is_estimated=True)
    return scoring.pack(out),model,timings


def evaluate_virtual_sensor(d,cache,scope):
    fields=mapping(d)
    cols=inputs(fields)
    a=project(d,cache)
    plan=scope["plan"]
    blob,model,timings=freeze(a,cols,plan)
    # 完整测试通道只在预测字节串冻结之后交给评分模块。
    summary,scores=scoring.score(blob,a["target"],plan,timings)
    counts=dict(returned=summary["channel"]["metrics"]["multi"]["n"],
                empty=int((~np.isfinite([a[k] for k in cols]).any(axis=0)).sum()),
                missing=int((~np.isfinite(a["target"])).sum()))
    return dict(scope=scope,model_version=digest(model),model=model,target=TARGETS[d["farm_id"]],
                unit="°C" if fields["target"]["unit"]=="Celsius" else "原温度尺度，单位未核实",
                counts=counts,features=cols,fields=fields,experiments=summary,is_estimated=True,
                frozen=sha256(blob).hexdigest(),scored=sha256(scores).hexdigest(),gaps=d["gaps"][:20],
                evidence_id="V-"+d["dataset_id"]+"-"+digest(scope)[:10],_blobs=(blob,scores))
