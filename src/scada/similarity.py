"""同一匿名时间轴的 M4 检索。排序函数的参数中没有历史续段、状态、档案或标签。"""
from collections import Counter
from pathlib import Path
from time import perf_counter
import numpy as np

from .forecast import at, plan_for, position, scope_for
from .quality import value
from .readers import digest, read_projection, timestamp

VERSION = digest(["same-axis-v1", Path(__file__).read_text("utf8")])
FOLLOW, SHORTLIST, LIMIT = 6, 16, 5


def describe_similarity(d, options, algorithm):
    plan = plan_for(d)
    hours, channels = options["hours"], options["channels"]
    if hours not in (6,24) or channels not in ("power","both") or plan["reason"]:
        raise ValueError("INVALID_RANGE")
    wind_ok = d["schema"]["wind_verified"] and d["schema"]["wind"] in d["signals"]
    if channels=="both" and not wind_ok:
        raise ValueError("WIND_UNVERIFIED")
    end=position(plan,options["t"])
    if end+1 < hours*6:
        raise ValueError("INVALID_RANGE")
    return dict(**scope_for(d), mode="similarity", algorithm=algorithm, method=VERSION,
                wind=d["schema"]["wind"] if wind_ok else None, verified=d["status_verified"],
                hours=hours, channels=channels, t=at(plan,end), axis=plan["start"],
                tool="search_similar_windows")


def grid(d,cache,stop=None):
    """保留缺行、冲突、空信号。列为功率、风速、原状态码。stop 是排他上界。"""
    plan=plan_for(d)
    origin=timestamp(plan["start"])
    out=np.full((plan["length"] if stop is None else stop,3),np.nan)
    for t,s,w,p,*_ in read_projection(d,cache):
        i=int((timestamp(t)-origin).total_seconds())//600
        if i>=len(out):
            break
        out[i]=(value(p),value(w,True) if d["schema"]["wind_verified"] else None,
                int(s) if s.isascii() and s.isdigit() and len(s)<6 else None)
    return out


def normalize(x):
    """沿时间维度单窗标准化。常值窗口归零，绝对量级通过统计特征保留。"""
    mean=x.mean(axis=-2,keepdims=True)
    sd=x.std(axis=-2,keepdims=True)
    return (x-mean)/np.where(sd>1e-10,sd,1.)


def descriptors(x):
    z=normalize(x)
    # 12 段形状 + 绝对水平、波动、极值、首尾差和相邻变化幅度。
    paa=z.reshape(len(x),12,-1,x.shape[-1]).mean(axis=2)
    stats=np.stack((x.mean(1),x.std(1),x.min(1),x.max(1),x[:,-1]-x[:,0],
                    np.abs(np.diff(x,axis=1)).mean(1)),axis=1)
    return z,paa,stats


def pool(series,n,channels):
    """从文件首格固定分块。预留 6 格独立续段，不让某候选的结局变成其他候选的输入。
    只返回完整输入块。索引零点固定，缺格不改变后续候选的时间位置。
    """
    starts=np.arange(0,len(series)-n-FOLLOW+1,n+FOLLOW,dtype=int)
    x=series[starts[:,None]+np.arange(n),:channels]
    good=np.isfinite(x).all(axis=(1,2))
    return starts[good],x[good]


def band_dtw(q, batch):
    """Sakoe-Chiba 带内按反对角线并行，三种单调步，固定窗口长度归一化。"""
    n=len(q)
    r=max(1,n//10)
    prev2=np.full((n+1,len(batch)),np.inf)
    prev2[0]=0
    prev=np.full_like(prev2,np.inf)
    for k in range(2,2*n+1):
        i=np.arange(max(1,k-n,(k-r+1)//2),min(n,k-1,(k+r)//2)+1)
        j=k-i
        cur=np.full_like(prev,np.inf)
        cost=np.square(batch[:,j-1]-q[i-1]).mean(axis=-1).T
        cur[i]=cost+np.minimum(prev2[i-1],np.minimum(prev[i-1],prev[i]))
        prev2,prev=prev,cur
    return np.sqrt(prev[n]/n)


def rank(q, starts, x, rerank=True):
    """此处只接触输入值。来自候选的尺度只在合法历史输入上估计。"""
    if not len(starts) or not np.isfinite(q).all():
        return [],[],0.
    z,paa,stats=descriptors(x)
    qz,qp,qs=descriptors(q[None])
    scale=stats.std(axis=0)
    scale=np.where(scale>1e-9,scale,1.)
    level=np.sqrt(np.square((stats-qs)/scale).mean(axis=(1,2)))
    shape=np.sqrt(np.square(paa-qp).mean(axis=(1,2)))
    score=.6*shape+.4*level
    ids=np.lexsort((starts,score))[:SHORTLIST]
    quick=[dict(index=int(starts[i]),distance=float(score[i]),recall_rank=k+1)
           for k,i in enumerate(ids)]
    if not rerank:
        return quick[:LIMIT],[],0.
    tick=perf_counter()
    dtw=band_dtw(qz[0],z[ids])
    ordered=[dict(**item,dtw=float(dist),score=float(.6*dist+.4*level[i]))
             for i,item,dist in zip(ids,quick,dtw)]
    ordered.sort(key=lambda a:(a["score"],a["index"]))
    return quick[:LIMIT],ordered[:LIMIT],(perf_counter()-tick)*1000


def retrieve(series,end,n,channels,rerank=True):
    """查询末格包含在内。历史池被截断在查询首格之前。"""
    start=end+1-n
    if start<0 or end>=len(series) or n not in (36,144) or channels not in (1,2):
        raise ValueError("INVALID_RANGE")
    q=series[start:end+1,:channels]
    starts,x=pool(series[:start],n,channels)
    reason=("查询窗口含缺测或冲突，不能跨缺口检索" if not np.isfinite(q).all() else
            "查询前没有完整候选及一小时观察区间" if not len(starts) else
            "合格历史片段不足五段" if len(starts)<LIMIT else "")
    a,b,ms=rank(q,starts,x,rerank)
    return a,b,ms,len(starts),reason


def values(x):
    return [float(v) if np.isfinite(v) else None for v in x]


def card(series,axis,i,n,evidence_id):
    """状态仅在冻结排名后生成，用于说明差异，不进入距离。"""
    block=series[i:i+n]
    row=dict(evidence_id=evidence_id,index=i,start=at(axis,i),end=at(axis,i+n-1),
             states=dict(Counter(str(int(s)) if np.isfinite(s) else "未知" for s in block[:,2])))
    for k,col in enumerate(("power","wind")):
        y=block[:,k]
        valid=y[np.isfinite(y)]
        row[col]=dict(values=values(y),mean=float(valid.mean()) if len(valid) else None,
                      lo=float(valid.min()) if len(valid) else None,hi=float(valid.max()) if len(valid) else None,
                      missing=1-len(valid)/n)
    return row


def search_similar_windows(d,cache,spec):
    tick=perf_counter()
    if spec!=describe_similarity(d,spec,spec["algorithm"]):
        raise ValueError("SOURCE_CHANGED")
    axis=plan_for(d)
    end=position(axis,spec["t"])
    n=spec["hours"]*6
    series=grid(d,cache,end+1)
    first,best,ms,count,reason=retrieve(series,end,n,2 if spec["channels"]=="both" else 1)
    cards=[]
    for j,item in enumerate(best):
        i=item["index"]
        c=card(series,axis,i,n,"W"+str(j+1))
        c.update(item,follow_start=at(axis,i+n),follow_end=at(axis,i+n+FOLLOW-1))
        cards.append(c)
    res=dict(scope=spec,query=card(series,axis,end-n+1,n,"Q"),matches=cards,reason=reason,
             counts=dict(candidates=count,returned=len(cards)),rerank_ms=ms,initial=first)
    res["frozen"]=digest([spec,res["query"],cards])
    from ..retrieval.evidence_gate import check_windows
    if not check_windows(res,spec):
        raise ValueError("INVALID_RESULT")
    return res, (perf_counter()-tick)*1000


def get_window_followup(d,cache,frozen):
    """只接受通过范围校验的冻结对象，不接受用户时间戳或自由指定的片段。"""
    from ..retrieval.evidence_gate import check_windows
    spec=frozen["scope"]
    if not check_windows(frozen,describe_similarity(d,spec,spec["algorithm"])):
        raise ValueError("SOURCE_CHANGED")
    if not frozen["matches"]:
        return []
    stop=frozen["query"]["index"]
    past=grid(d,cache,stop)
    result=[]
    for m in frozen["matches"]:
        i=m["index"]+spec["hours"]*6
        y=past[i:i+FOLLOW,0]
        result.append(dict(evidence_id="F"+m["evidence_id"][1:],source=m["evidence_id"],
                           start=m["follow_start"],end=m["follow_end"],power=values(y),
                           observed=int(np.isfinite(y).sum())))
    return result
