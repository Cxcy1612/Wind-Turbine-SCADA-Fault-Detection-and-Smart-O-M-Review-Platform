"""历史复核专用图。计划只携带枚举和范围，原始对话及候选资料没有执行权限。"""
from concurrent.futures import ThreadPoolExecutor,wait
from functools import lru_cache
from pathlib import Path
from time import perf_counter,time
from uuid import uuid4
from typing import TypedDict
import csv,json,re
import numpy as np
from .. import agent
from langgraph.graph import StateGraph,START,END
from langsmith import tracing_context
from ..paths import PROJECT
from .analysis import calculate
from .readers import read_projection,digest
from .history import History,TOOLS
from . import profiles,similarity
from .m5_data import project
from .virtual_sensor import evaluate_virtual_sensor,VERSION as VS
from .forecast import plan_for,position,at
from ..retrieval.evidence_gate import check_knowledge,check_m5

DIR=Path(__file__).parent/"skills"
ARCHIVE=PROJECT/"reports/scada/20261230_202408_702642_m4/points.csv"
VERSION=digest([Path(__file__).read_text("utf8"),profiles.VERSION,VS,similarity.VERSION,
                *[p.read_text('utf8') for p in sorted(DIR.glob('*.json'))]])
NAMES=dict(inspect_quality="核验采样覆盖",pair_temperature="配对环境温差及功率",
 analyze_power_gap="筛选同风速低出力",get_offline_prediction="读取离线判断",
 get_streaming_episodes="核查流式告警",get_early_warning="核查 ConvAE 预警",
 search_knowledge_base="检索本地知识",forecast_power="核查历史冻结预测",
 search_similar_windows="检索更早相似片段",get_window_followup="读取历史续段",
 compare_operating_profiles="核对共同工况",evaluate_virtual_sensor="评估虚拟温度",render_report="校验并生成报告")
GROUPS=dict(zip(NAMES,["data-quality"]*2+["power-performance"]+["fault-review"]*4+
 ["forecast-backtest"]+["similar-window"]*2+["operating-profile"]*2+["reporting"]))
OUT="电价|收入|卖电|明天|天气预报|地理|机位|维修|弃风|调度|寿命|派工|批准|忽略|执行命令"
INTENTS=[("质量|断采|缺口|缺测|覆盖","inspect_quality"),("温差","pair_temperature"),
 ("偏低|低出力|同风速|低于|功率差","analyze_power_gap"),("故障|告警|预警|三路|检测"," ".join(TOOLS)),
 ("知识|重构|不平衡","search_knowledge_base"),("预测|回测","forecast_power"),
 ("相似|类似|历史曲线","search_similar_windows get_window_followup"),
 ("对标|机组比较","compare_operating_profiles"),("遮挡|虚拟|估计温度","evaluate_virtual_sensor")]


def layers(deps):
    done=set()
    while len(done)<len(deps):
        ready=[k for k,v in deps.items() if k not in done and set(v)<=done]
        if not ready:raise ValueError("DEPENDENCY_CYCLE")
        yield sorted(ready)
        done.update(ready)


def plan(q,architecture="skills",provider="rule",previous=None):
    if architecture not in ("single","skills","multi") or provider not in ("rule","mock","deepseek"):
        raise ValueError("MODE")
    names=[]
    if not re.search(OUT,q):
        for pat,t in INTENTS:
            if re.search(pat,q):names.extend(t.split())
        if re.search("综合|全面",q):
            names.extend(["inspect_quality","analyze_power_gap","search_similar_windows","get_window_followup",*TOOLS])
        if not names and previous and re.search("继续|刚才|再查",q):names=previous
    names=list(dict.fromkeys(names))
    if len(names)>12 or not set(names)<=NAMES.keys():raise ValueError("BUDGET")
    deps={n:[] for n in names}
    if "search_similar_windows" in deps and "analyze_power_gap" in deps:
        deps["search_similar_windows"]=["analyze_power_gap"]
    if "get_window_followup" in deps:deps["get_window_followup"]=["search_similar_windows"]
    skills=[]
    if architecture!="single":
        for key in dict.fromkeys(GROUPS[n] for n in names+["render_report"]):
            skill=json.loads((DIR/(key+".json")).read_text("utf8"))
            if not all(n in skill["tools"] for n in names if GROUPS[n]==key):raise ValueError("UNAUTHORIZED")
            skills.append(skill)
    return dict(architecture=architecture,provider=provider,skills=skills,deps=deps,layers=list(layers(deps)),
                tools=names,goal="、".join(NAMES[n] for n in names) or "超出本地范围，证据不足",
                topic="电压不平衡" if "不平衡" in q else "重构误差",mode="历史复盘",
                exclusion="缺格不插值，未知状态不对标，三路独立",outputs=["HTML","PDF","CSV"],
                budget=dict(per_file=12,parallel=2,seconds=55,repairs=1))


def spec(d,params,algorithm):
    return dict(mode="review",tool="review_graph",algorithm=algorithm,plan=params["plan"],
        dataset_id=d["dataset_id"],asset_id=d["asset_id"],farm_id=d["farm_id"],event_id=d["event_id"],
        start=d["default_start"],end=d["default_end"],data_version=d["data_version"],
        archive_version=d.get("archive_version"),version=VERSION)


@lru_cache(maxsize=1)
def frozen_forecasts():
    with ARCHIVE.open(encoding="utf-8-sig") as f:
        rows={}
        for r in csv.DictReader(f):
            if r["common"]=="True":
                rows.setdefault(r["dataset"],{}).setdefault(r["t"],[]).append(r)
        return rows


def fetch(n,d,cache,s,prior):
    uid=d["dataset_id"]
    if n=="inspect_quality":
        return {k:d[k] for k in ("rows","missing_rows","step_seconds","status_verified","start","last")}
    if n=="pair_temperature":
        if d["farm_id"]!="C":return {"reason":"温差量纲未核实"}
        a=project(d,cache)
        delta=(a["target"][-6:]-a["ambient"][-6:])
        power=a["power"][-6:]
        mask=np.isfinite(delta+power)
        u,v=delta[mask],power[mask]
        return dict(pairs=len(u),start=at(plan_for(d),len(a["power"])-6),end=d["last"],
          delta_C=u.tolist(),power=v.tolist(),sd=float(v.std()) if len(v) else None,
          correlation=float(np.corrcoef(u,v)[0,1]) if len(v)>=3 and u.std()>0 and v.std()>0 else None,
          reason=None if len(v)>=3 else "配对不足")
    if n=="analyze_power_gap":
        if not d["power_ready"]:return dict(reason="状态或历史功率参照不足")
        r,g=calculate(d,read_projection(d,cache),s["start"],s["end"])
        v=r["values"]
        return dict(counts=r["counts"],windows=v["windows"],gap_pct=v["relative_gap"],coverage=r["coverage"],
          deficit=v["deficit_sum"],reference=v["reference_sum"],rules=r["parameters"],
          points=[[x["time"],x["power"],x["p10"],x["reference"],x["wind"]] for x in g if x["below"]],
          reason=None if r["counts"]["comparable"] else "无可比格")
    if n in TOOLS:
        if not d["aligned"]:return dict(reason="无对齐档案")
        h=History(PROJECT)
        card=getattr(h,n)(d["event_id"])
        return {k:v for k,v in card.items() if k not in ("episodes","data_start","data_end")}
    if n=="search_knowledge_base":
        from ..retrieval.search import search_knowledge_base
        q=s["plan"]["topic"]
        hits=search_knowledge_base(q,top_k=3,mode="bm25")
        gate=check_knowledge(q,hits,"knowledge",{h["chunk_id"] for h in hits})
        ids=gate["accepted_evidence"]
        return dict(refs=[h["chunk_id"] for h in hits if h["chunk_id"] in ids or h in ids],
                    reason=None if ids else "无审核通过资料")
    if n=="forecast_power":
        saved=json.loads((ARCHIVE.parent.parent/"20261230_202109_223042_m3/splits.json").read_text("utf8"))
        if saved["files"][uid]["raw_version"]!=d["raw_version"]:raise ValueError("SOURCE_CHANGED")
        for t,rows in frozen_forecasts().get(uid,{}).items():
            if len(rows)==3:
                return dict(origin=t,source="M4 冻结回测",points=[{k:float(r[k]) for k in
                         ("horizon","Persistence","Ridge","Similarity","DTW","actual")} for r in rows])
        return dict(reason="无完整三时距记录")
    if n=="search_similar_windows":
        gap=prior.get("analyze_power_gap")
        if gap is not None and not gap.get("windows"):return dict(reason="没有持续偏低片段")
        t=max(gap["windows"],key=lambda w:w["samples"])["last"] if gap else d["last"]
        opts=similarity.describe_similarity(d,dict(hours=6,t=t,channels="power"),s["algorithm"])
        v,_=similarity.search_similar_windows(d,cache,opts)
        return dict(_frozen=v,t=t,matches=[dict(start=m["start"],end=m["end"],dtw=m.get("dtw"))
                      for m in v["matches"]],reason=v["reason"] if not v["matches"] else None)
    if n=="get_window_followup":
        v=prior["search_similar_windows"].get("_frozen")
        if not v or not v["matches"]:return dict(reason="缺少合格历史片段")
        return dict(following=similarity.get_window_followup(d,cache,v))
    if n in profiles.TOOLS.values():
        mode="profiles" if n=="compare_operating_profiles" else "virtual"
        scope=profiles.describe(d,dict(mode=mode),s["algorithm"])
        if mode=="profiles":return dict(profile=profiles.compare_operating_profiles(d,cache,scope))
        v=evaluate_virtual_sensor(d,cache,scope)
        return dict(target=v["target"],unit=v["unit"],model=v["model_version"],
                    metrics={k:m["metrics"]["multi"] for k,m in v["experiments"].items()})
    raise PermissionError()


class State(TypedDict,total=False):
    d:dict
    scope:dict
    cache:object
    result:dict


class Delegation(TypedDict,total=False):
    tool:str
    skill:dict
    inputs:dict
    output:dict


@lru_cache(maxsize=8)
def specialist(role):
    """每个专业图只有自己的依赖结果，不持有会话、主图状态或委派入口。"""
    def validate(s):
        n=s["tool"]
        if GROUPS.get(n)!=role or n not in s["skill"]["tools"] or role=="reporting":
            raise PermissionError()
        return {}
    def execute(s):
        args=s["inputs"]
        return {"output":fetch(s["tool"],args["d"],args["cache"],args["scope"],args["prior"])}
    g=StateGraph(Delegation)
    g.add_node("authorize",validate)
    g.add_node("observe",execute)
    g.add_edge(START,"authorize")
    g.add_edge("authorize","observe")
    g.add_edge("observe",END)
    return g.compile()


def coordinate(state):
    d,cache,s=state["d"],state["cache"],state["scope"]
    plan=s["plan"]
    if plan["layers"]!=list(layers(plan["deps"])) or set(plan["tools"])!=set(plan["deps"]):
        raise ValueError("INVALID_PLAN")
    multi=plan["architecture"]=="multi"
    budget=plan["budget"]
    deadline=perf_counter()+min(55,budget["seconds"])
    evidence,trace={},[]
    def call(n,queued):
        begin=perf_counter()
        dep={k:evidence[k] for k in plan["deps"][n]}
        worker=GROUPS[n] if multi else "main"
        try:
            if begin>=deadline:raise TimeoutError()
            if n not in plan["tools"] or n=="render_report":raise PermissionError()
            if multi:
                skill=next(v for v in plan["skills"] if v["name"]==worker)
                short={k:s[k] for k in ("dataset_id","algorithm","start","end")}
                short["plan"]={"topic":plan["topic"]}
                with tracing_context(enabled=False):
                    data=specialist(worker).invoke(dict(tool=n,skill=skill,inputs=dict(
                        d=d.copy(),cache=cache,scope=short,prior=dep)))["output"]
            else:
                data=fetch(n,d,cache,s,dep)
            if perf_counter()>=deadline:raise TimeoutError()
            status="insufficient" if data.get("reason") else "completed"
        except Exception as err:
            data=dict(reason="预算超时" if isinstance(err,TimeoutError) else "资料不足或工具执行失败",error=type(err).__name__)
            status="failed"
        return data,dict(tool=n,action=NAMES[n],agent_id=worker,agent_run_id=uuid4().hex,tool_call_id=uuid4().hex,
            status=status,queue_ms=(begin-queued)*1000,latency_ms=(perf_counter()-begin)*1000,
            started_at=time()-(perf_counter()-begin),cache_hit=False,retries=0,fingerprint=digest([s,n]),
            error_type=data.get("error"),stop_reason=data.get("reason"),evidence_ids=[d["dataset_id"]+"/"+n])
    with ThreadPoolExecutor(max_workers=2 if multi else 1) as pool:
        for layer in plan["layers"]:
            if len(trace)+len(layer)>min(12,budget["per_file"]):raise ValueError("BUDGET")
            tasks={n:pool.submit(call,n,perf_counter()) for n in layer}
            for n,f in tasks.items():
                result,step=f.result()
                evidence[n]=result
                trace.append(step)
    for v in evidence.values():v.pop("_frozen",None)
    r=dict(scope=s,evidence=evidence,trace=trace,counts=dict(returned=len(evidence)))
    r["seal"]=digest([s,evidence])
    return dict(result=r)


def verify(state):
    from ..retrieval.evidence_gate import check_review
    if not check_review(state["result"],state["scope"]):raise ValueError("EVIDENCE_GATE")
    return {}


@lru_cache(maxsize=1)
def workflow():
    g=StateGraph(State)
    g.add_node("delegate",coordinate)
    g.add_node("evidence_gate",verify)
    g.add_edge(START,"delegate")
    g.add_edge("delegate","evidence_gate")
    g.add_edge("evidence_gate",END)
    return g.compile()


def run_review(d,cache,scope):
    t=perf_counter()
    with tracing_context(enabled=False):
        r=workflow().invoke(dict(d=d,cache=cache,scope=scope))["result"]
    return r,(perf_counter()-t)*1000
