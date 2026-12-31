"""本地 LangGraph 分支。异步文件工具通过 M2 执行，追问只读取已核验的同任务快照。"""
from functools import lru_cache
from time import perf_counter
from typing import TypedDict
from langgraph.graph import StateGraph, START, END
from langsmith import tracing_context

from ..retrieval.evidence_gate import check_m5
from .profiles import aggregate, compare_operating_profiles, TOOLS


class State(TypedDict,total=False):
    d:dict
    cache:object
    scope:dict
    result:dict
    ms:float
    snapshots:list
    scopes:list
    question:str
    report:dict


def verify(state):
    if "snapshots" in state:
        pairs=zip(state["snapshots"],state["scopes"],strict=True)
    else:
        pairs=[(state["result"],state["scope"])]
    for r,s in pairs:
        if not check_m5(r,s):
            raise ValueError("INVALID_OUTPUT")
    return {}


def fmt(x):
    return "不可用" if x is None else f"{x:.5f}"


def explain(state):
    records=state["snapshots"]
    r=records[0]
    q=state["question"]
    view={}
    if r["scope"]["mode"]=="profiles":
        view=aggregate(records)
        if view["reason"]:
            text=view["reason"]
        elif any(k in q for k in ("不具备","不能","区间","排除")):
            width=r["scope"]["width"]
            outside=sorted(set(view["all_bins"])-set(view["common"]))
            text="已观测范围内未共同达标的箱 "+("、".join(f"[{k*width:g}, {(k+1)*width:g})" for k in outside) or "无")+"。没有数据的箱也不能比较。"
        elif any(k in q for k in ("波动","稳定","平稳")):
            text=f"共同达标 {len(view['stable'])} 箱，每箱取连续六格功率标准差的中位数，再除以文件参考值。越小表示相对波动越小。"
            text+="，".join(x["dataset_id"]+" 为 "+fmt(x["stability"]) for x in view["summary"])
        elif any(k in q for k in ("温差","振动","温度")):
            text="请在逐箱证据中比较绿色共同区间的 P50。仅 C 场核实了同单位温差，振动方向和量纲按场站分别定义。"
        elif not q or any(k in q for k in ("出力","功率","更高","对标","风速")):
            text=f"共同 {len(view['common'])} 箱。各箱同权的相对功率 P50 均值为 "
            text+="，".join(x["dataset_id"]+" "+fmt(x["relative"]) for x in view["summary"])
            text+="。各文件单独按状态 0 的 P95 归一，不能判断绝对出力高低。"
        else:
            text="仅能按当前共同箱回答出力、波动及覆盖范围问题。"
    else:
        if any(k in q for k in ("无法","缺口","不能","断采")):
            text=f"此文件有 {r['counts']['empty']} 格全部辅助输入缺失，无法估计。真实缺测没有评分真值。"
        elif any(k in q for k in ("误差","小时","整段","散点")):
            mode="day" if "24" in q or "一天" in q else "hour" if "小时" in q else "channel" if "整" in q else "scatter"
            row=r["experiments"][mode]["metrics"]["multi"]
            label={"day":"连续 24 小时","hour":"连续 1 小时","channel":"整段通道","scatter":"随机散点"}[mode]
            text=f"{r['target']}人工遮挡（{label}），参与共同评分 {row['n']} 格，多变量 Ridge 的 MAE 为 {fmt(row['mae'])}，RMSE 为 {fmt(row['rmse'])}（{r['unit']}）。实际缺口不能据此评分。"
        else:
            text="本轮多变量输入为 "+ "、".join(r["fields"][k]["field"]+" "+r["fields"][k]["description"] for k in r["features"])+"。未使用目标历史或同源统计量。"
    if any(k in q for k in ("故障","寿命","损失","维修","健康","停机")):
        text="本实验没有支持此类结论的证据。请核对原始检测与运行记录。"
    return dict(report=dict(comparison=view,answer=text,refs=[r["evidence_id"] for r in records]))


@lru_cache(maxsize=3)
def graph(mode):
    g=StateGraph(State)
    g.add_node("evidence_gate",verify)
    if mode=="ask":
        g.add_node("explain",explain)
        g.add_edge(START,"evidence_gate")
        g.add_edge("evidence_gate","explain")
        g.add_edge("explain",END)
    else:
        def perform(state):
            fn=compare_operating_profiles
            if mode=="virtual":
                from .virtual_sensor import evaluate_virtual_sensor
                fn=evaluate_virtual_sensor
            begin=perf_counter()
            result=fn(state["d"],state["cache"],state["scope"])
            result["seal"]=seal(result)
            return dict(result=result,ms=(perf_counter()-begin)*1000)
        g.add_node(TOOLS[mode],perform)
        g.add_edge(START,TOOLS[mode])
        g.add_edge(TOOLS[mode],"evidence_gate")
        g.add_edge("evidence_gate",END)
    return g.compile()


def seal(result):
    from .readers import digest
    return digest({k:v for k,v in result.items() if k not in ("_blobs","seal")})


def run_tool(d,cache,scope):
    with tracing_context(enabled=False):
        s=graph(scope["mode"]).invoke(dict(d=d,cache=cache,scope=scope))
    return s["result"],s["ms"]


def answer(snapshots,scopes,question):
    with tracing_context(enabled=False):
        return graph("ask").invoke(dict(snapshots=snapshots,scopes=scopes,question=question))["report"]
