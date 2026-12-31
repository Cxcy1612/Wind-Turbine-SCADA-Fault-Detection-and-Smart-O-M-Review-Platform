"""M1 的 LangGraph 只读分支。按意图选证据，所有数字由本地计算结果直接渲染。"""
import re
from time import perf_counter
from typing import TypedDict

from langgraph.graph import StateGraph, START, END
from langsmith import tracing_context

from ..agent.tool_registry import ToolSpec, obj, TEXT
from ..agent.governance import Fault, REASONS, classify
from .supplement import adjacent
from .history import TOOLS
from .service import Problem, Trace

CODES={"state_missing":"缺行","state_conflict":"冲突隔离","state_unknown":"状态未知",
       "invalid_wind":"风速缺失或无效","invalid_power":"功率缺失或无效",
       "insufficient_bin":"同箱样本不足","near_zero":"参照非正或接近零"}
STATUS={"anomaly":"异常","review_required":"待复核","normal":"正常"}


def read_scada_evidence(task_id,session_id,*,workspace):
    # 原 get_event_evidence 包含综合结论，不注册到此分支。只允许读取服务端校验过的任务。
    from types import SimpleNamespace
    result,_=workspace.resolve(SimpleNamespace(task_id=task_id,session_id=session_id))
    return {k:v for k,v in result.items() if k not in ("points","trace")}


class Turn(TypedDict,total=False):
    req: object
    trace: Trace
    intent: str
    result: dict
    response: dict
    checks: list
    limitation: str


def select(state):
    q=state["req"].query
    for intent,pat in [("unsupported","电价|弃风量|收入|经济损失|天气|预测明天|控制指令|维修|修改|工单"),
                       ("gap","补检|缺口|缺测|间断|停机|断采|缺行"),("excluded","排除|剔除|不计|过滤"),
                       ("states","状态|工况|占比"),("reason","标出来|标出|标记|为什么这段|这段为什么|这个片段|偏低片段"),
                       ("curve","分箱|基线|曲线|参照怎么|参照如何"),("power","表现|差距|功率|发电|出力|风速|偏低|能分析|覆盖率")]:
        if re.search(pat,q):
            return {"intent":intent}
    return {"intent":"other"}


def _raw(r,intent,chosen):
    v,c,p=r["values"],r["counts"],r["parameters"]
    labels={"state_"+s["code"]:s["label"] for s in v["states"]}
    states="，".join(f"{s['label']} {s['count']} 格（{s['share']:.2%}）" for s in v["states"] if s["count"])
    if intent=="gap":
        gaps=c["excluded"].get("state_missing",0)
        hours=gaps*r["quality"]["step_seconds"]/3600
        return f"选区内缺少 {gaps} 个采样点，合计 {hours:g} 小时。缺测不能证明停机，需独立的启停记录核实。",["S"]
    if intent=="states":
        note="状态码只按原码统计，未核实各码含义。" if not r["quality"]["status_verified"] else "无功率限制不等于设备健康，限功率也不能证明电网弃风。"
        return f"选区共 {c['expected']} 个预期格。{states}。{note}",["S"]
    if intent=="excluded":
        why="，".join(f"{labels.get(k,CODES.get(k,k))} {n} 格" for k,n in c["excluded"].items())
        return (f"排除 {c['expected']-c['comparable']} 格。"+(why+"。" if why else "")+
                f"按状态、信号、分箱、近零门槛依次排除，每格只计一次。参照中位数须大于 {p['min_reference']:g}。"),["S","P"]
    if "STATUS_UNVERIFIED" in r["reason_codes"]:
        return "本文件缺少可核实的状态列或状态定义，不能筛选无功率限制工况。仅保留原始测量和原码统计。",["S"]
    if r["reason_codes"]:
        if any(x in r["reason_codes"] for x in ("MISSING_SIGNAL","SIGNAL_UNVERIFIED")):
            why="风速、功率字段或单位未核实。"
        elif not c["valid_state0"]:
            why="没有状态 0 且风速功率均有效的时间格。"+states+"。缺测不能证明停机。"
        elif "NO_TRAIN_SPLIT" in r["reason_codes"]:
            why="缺少独立训练段。"
        elif "SMALL_DENOMINATOR" in r["reason_codes"]:
            why="参照合计未超过分母门槛。"
        else:
            why="同箱样本不足或参照接近零，无法形成有效分母。"
        return f"{why}选区内可比 {c['comparable']} 格，差距不可用。",["S","B","P"]
    if intent=="reason":
        if chosen:
            w=v["windows"][int(chosen[1:])-1]
            coverage=f"，按十分钟平均格覆盖 {w['coverage_minutes']} 分钟" if w["coverage_minutes"] else ""
            return (f"{w['start'].replace('T',' ')} 起，连续 {w['samples']} 个无功率限制样本的实测功率严格低于各自风速箱的历史 P10，达到至少 {p['consecutive']} 格的规则。"
                    f"首末跨度 {w['span_minutes']} 分钟{coverage}。这是统计线索，不能确认故障。"),[chosen,"B"]
        return (f"已检查 {c['comparable']} 个可比点。实测严格低于同箱 P10 且连续至少 {p['consecutive']} 格的片段共 {len(v['windows'])} 条。"
                "缺测、状态变化或无有效参照都会中断。"),["P","B"]
    if intent=="curve":
        ref=r["reference"]
        return (f"同文件更早的{ref['source']}段有 {ref['samples']} 个有效状态 0 点。按 {p['bin_width']:g} m/s 左闭右开分箱，每箱至少 {p['min_samples']} 点。"
                f"共 {ref['valid_bins']} 个有效箱。P50 作参照，P10 至 P90 是历史分布范围，空箱不外推。"),["B"]
    if intent=="power":
        gap=v["relative_gap"]
        direction="低于" if gap>0 else "高于" if gap<0 else "等于"
        return (f"同风速下，选区实测合计{direction}参照，按参照减实测计算的相对差距为 {gap:+.4f}%。"
                f"{c['valid_state0']} 个有效状态 0 点中有 {c['comparable']} 个可比，覆盖率 {r['coverage']:.2%}。"
                f"发现 {len(v['windows'])} 个持续偏低片段。仅在原数据尺度上比较，不能据此确认设备故障。"),["P","B"]
    return "可询问选区状态、同风速出力、排除原因或点击片段查看依据。历史检测请使用独立归档入口。",["S"]


def _history(r):
    off,stream,ae=(r["cards"][k] for k in TOOLS)
    lines=[]
    if off:
        lines.append(f"离线判断{STATUS[off['status']]}，平均异常概率 {off['probability']:.2%}。")
    if stream:
        lines.append(f"流式关联告警 {stream['count']} 段。" if stream["count"] is not None else "关联口径缺失，段数不可用。")
    if not ae:
        lines.append("缺少可用的预警归档，不能判断是否检出。")
    elif not ae["detected"]:
        lines.append(f"回看 {ae['lookback_days']:g} 天未检出提前预警，提前量为空。未检出不能证明设备正常。")
    else:
        e=ae["episodes"][0]
        lines.append(f"ConvAE 最早提前 {ae['lead_days']:.2f} 天。首段首末跨度 {e['span_hours']:g} 小时，记录 {e['windows']} 个小时窗口，窗口数不代表确认持续时长。")
    if not r["aligned"]:
        lines.append("时间轴未核实，以上只列各自归档，不能叠加或做跨来源判断。")
    elif off and ae:
        lines.append("离线判断覆盖分析窗口，提前预警检查窗口前的回看期，两者时间范围和检测目标不同。")
    lines.append("不能据此确认设备故障或部件损坏。")
    return "".join(lines),list(r["evidence"])


def render(state):
    r,q=state["result"],state["req"]
    scope=r["scope"]
    if any(x!=scope["event_id"] for x in re.findall(r"(?:事件|event)\s*[#号]?\s*([0-9]+)",q.query,re.I)):
        raise Problem("SCOPE_MISMATCH","只能追问当前文件或当前事件。")
    chosen=None
    if q.evidence_id:
        chosen=next((k for k,v in r["evidence"].items() if v["evidence_id"]==q.evidence_id and k.startswith("L")),None)
        if not chosen:
            raise Problem("INVALID_REFERENCE","片段引用与当前任务不匹配。")
    if state["intent"]=="unsupported":
        answer,refs="本地 SCADA 只能支持历史运行对照，缺少相应的外部信息和控制权限。",[]
    elif r["kind"]=="history" and state["intent"]=="gap":
        s=r["sampling"]
        if s:
            answer=(f"已核对事件窗口，缺少 {s['missing']} 个 {s['step_seconds']//60} 分钟采样点，合计 {s['hours']:g} 小时。"
                    "缺测不能证明停机，需独立的启停记录核实。")
            refs=["D0"]
        else:
            answer,refs="时间轴未核实，无法对照原始采样间断。缺测不能证明停机。",[]
    elif r["kind"]=="history":
        answer,refs=_history(r)
    else:
        intent=state["intent"]
        if chosen and intent=="other" and re.search("为什么|依据|解释",q.query):
            intent="reason"
        answer,refs=_raw(r,intent,chosen)
    checks=state.get("checks",[])
    if checks:
        for check in checks:
            label="功率" if check["signal"]=="power" else "风速"
            answer+=f'{check["side"]}状态码为 0 且{label}有效的实测点有 {check["count"]} 个。'
        refs=list(dict.fromkeys([*refs,"D0" if r["kind"]=="history" else "S"]))
    partial=None
    reason=state.get("limitation")
    if reason:
        partial=dict(obtained=[r["evidence"][k]["evidence_id"] for k in refs],
                     missing="尚未取得缺口两侧完整的有效测点",stop_reason=reason,
                     uncertain="缺测不能证明停机，无法由此判断设备故障。",
                     advice="请核对采集记录及独立启停记录。")
        answer+=REASONS.get(reason,"未完成补检")+"。"+partial["uncertain"]
    return {"response":dict(answer=answer,checks=checks,partial=partial,citations=[r["evidence"][k]["evidence_id"] for k in refs],
                            task_id=r["task_id"],scope=scope,generation="local_rules")}


def validate(state):
    t=perf_counter()
    r,res=state["result"],state["response"]
    if (res["task_id"]!=state["req"].task_id or any(k not in r["evidence_ids"] for k in res["citations"])
            or any(e["scope"]!=res["scope"] for e in r["evidence"].values())):
        raise Problem("INVALID_REFERENCE","证据校验失败，请重选范围。")
    state["trace"].check_ms=(perf_counter()-t)*1000
    return {"response":dict(res,validated=True)}


def build_scada_workflow(workspace):
    # 文件分析有独立的作用域和只读白名单，复用原 ToolSpec 与 LangGraph，不给模型开放路径或执行权限。
    spec=ToolSpec("read_scada_evidence","核对本轮分析证据",obj(dict(task_id=TEXT,session_id=TEXT),strict=True),
                  obj(dict(task_id=TEXT)),("task_id","session_id"),(),read_scada_evidence)
    def read(state):
        q=state["req"]
        args=spec.normalize(dict(task_id=q.task_id,session_id=q.session_id))
        trace=state["trace"]
        # 先核对会话，使用服务器选区构造指纹。工具读取时再核对文件版本。
        authorized,_=workspace.selection(q)
        trace.scope=dict(authorized["scope"])
        if any(x!=trace.scope["event_id"] for x in re.findall(r"(?:事件|event)\s*[#号]?\s*([0-9]+)",q.query,re.I)):
            raise Problem("SCOPE_MISMATCH","只能追问当前文件或当前事件。")
        def read_scada_evidence():
            return spec.handler(**args,workspace=workspace)
        r=trace.call(read_scada_evidence,"服务端选区",lambda r:r["counts"]["comparable"] if r["kind"]=="raw"
                     else len(r["evidence"]),cached=True,sufficient=lambda r: bool(r["evidence_ids"]),
                     proofs=lambda r:r["evidence_ids"],validate=lambda r:r["scope"]==trace.scope and
                     r["task_id"]==trace.task_id and all(e["scope"]==trace.scope for e in r["evidence"].values()))
        trace.actions[-1]["source"]=r["scope"]["dataset_id"] or "独立事件 "+r["scope"]["event_id"]
        return {"result":r}
    def supplement(state):
        q=state["req"]
        trace=state["trace"]
        if state["intent"]!="gap" or not re.search("补检|缺口前后|复查|间断前后",q.query):
            return {}
        checks=[]
        reason=None
        try:
            for check in adjacent(workspace,state["result"],trace,"wind" if "风速" in q.query else "power"):
                checks.append(check)
            if len(checks)!=2 or not all(c["count"] for c in checks):reason="missing_data"
        except Exception as exc:
            reason=classify(exc)
            if reason in ("scope_mismatch","source_changed","cancelled"):raise
        if reason:trace.control.stop=reason
        return {"checks":checks,"limitation":reason}

    def verify(state):
        # 文件变化或任务淘汰后禁止使用旧证据，即便仅返回部分结果。
        if state.get("checks"):workspace.resolve(state["req"])
        ctrl=state["trace"].control
        if ctrl.stop!="time_budget":ctrl.check()
        checked=validate(state)
        if ctrl.stop!="time_budget":ctrl.check()
        return checked

    graph=StateGraph(Turn)
    for name,fn in [("select",select),("evidence",read),("supplement",supplement),("render",render),("validate",verify)]:
        graph.add_node(name,fn)
    for a,b in zip([START,"select","evidence","supplement","render","validate"],["select","evidence","supplement","render","validate",END]):
        graph.add_edge(a,b)
    return graph.compile()


def ask(workspace,req,trace):
    with tracing_context(enabled=False):
        with workspace.lock:
            if workspace.agent is None:
                workspace.agent=build_scada_workflow(workspace)
            graph = workspace.agent
        result=graph.invoke({"req":req,"trace":trace})["response"]
    return dict(**result,trace=trace.finish(workspace.log_dir,origin="local_rules"))
