"""M4 受限 LangGraph。文本召回只索引本轮已验明的派生说明，不能回到历史档案。"""
from functools import lru_cache
from typing import TypedDict
import re
from langgraph.graph import StateGraph, START, END
from langsmith import tracing_context
from ..retrieval.bm25 import BM25
from ..retrieval.evidence_gate import check_windows, in_scope
from .similarity import get_window_followup,search_similar_windows
from .service import Problem


class Search(TypedDict,total=False):
    dataset:dict
    cache:object
    scope:dict
    result:dict
    elapsed_ms:float


@lru_cache(maxsize=1)
def search_graph():
    """后台任务中的只读检索分支。先完成排序、审查，再允许 M2 提交检查点。"""
    def search(state):
        r,ms=search_similar_windows(state["dataset"],state["cache"],state["scope"])
        return dict(result=r,elapsed_ms=ms)

    def verify(state):
        if not check_windows(state["result"],state["scope"]):
            raise ValueError("INVALID_RESULT")
        return {"result":state["result"]}

    graph=StateGraph(Search)
    graph.add_node("search_similar_windows",search)
    graph.add_node("evidence_gate",verify)
    graph.add_edge(START,"search_similar_windows")
    graph.add_edge("search_similar_windows","evidence_gate")
    graph.add_edge("evidence_gate",END)
    return graph.compile()


def run_search(dataset,cache,scope):
    with tracing_context(enabled=False):
        result=search_graph().invoke(dict(dataset=dataset,cache=cache,scope=scope))
    return result["result"],result["elapsed_ms"]


class Turn(TypedDict,total=False):
    question:str
    result:dict
    scope:dict
    intent:str
    trace:object
    dataset:dict
    cache:object
    following:list
    answer:str
    texts:list
    refs:list


def route(state):
    q=state["question"]
    if not check_windows(state["result"],state["scope"]):
        raise Problem("SCOPE_MISMATCH","选区证据无效。",409)
    if re.search("维修|概率|故障|停机|档案|未来|预测|查询段后|本段后",q):
        intent="unsupported"
    elif re.search("后续|接下来|后来|之后|一小时",q):
        intent="follow"
    elif re.search("差异|不同|区别|工况",q):
        intent="diff"
    elif re.search("相似|类似|走势|曲线|为什么|历史",q):
        intent="why"
    else:
        intent="unsupported"
    return {"intent":intent}


def retrieve(state):
    r=state["result"]
    scope=state["scope"]
    if state["intent"]=="unsupported" or not r["matches"]:
        return {}
    if state["intent"]=="follow":
        trace=state["trace"]
        known=state["following"]
        # 已冻结的历史续段只作幂等读取，记录缓存命中。
        def valid(items):
            return len(items)==len(r["matches"]) and all(
                f["source"]==m["evidence_id"] and f["start"]==m["follow_start"] and
                f["end"]==m["follow_end"] and len(f["power"])==6 and f["end"]<r["query"]["start"]
                for f,m in zip(items,r["matches"]))
        if known:
            if not valid(known):
                raise Problem("SOURCE_CHANGED","历史续段不匹配。",409)
            return {}
        items=trace.call(get_window_followup,scope["dataset_id"],lambda a:len(a),
                         state["dataset"],state["cache"],r,params={"frozen":r["frozen"]},
                         proofs=lambda a:[f["evidence_id"] for f in a],validate=valid)
        trace.actions[-1]["evidence_ids"]=[f["evidence_id"] for f in items]
        return {"following":items}
    # 文档仅描述已获准的 W 证据。时间按最后一个已完整观察格标记。
    docs=[]
    q=r["query"]
    for i,m in enumerate(r["matches"],1):
        delta=m["power"]["mean"]-q["power"]["mean"]
        text=f'{m["evidence_id"]} 的平均功率与查询相差 {delta:+.5f}（原数据尺度）'
        if m["wind"]["mean"] is not None and q["wind"]["mean"] is not None:
            text+=f'，平均风速差 {m["wind"]["mean"]-q["wind"]["mean"]:+.2f} m/s'
        doc=dict(doc_id="D"+str(i),source=m["evidence_id"],title="相似曲线工况差异",
                 text=text,keywords=["历史","类似","走势","不同","为什么","区别","这些"],
                 source_type="derived",scope="time_verified",timestamp=m["end"],available_at=m["end"],
                 farm_id=scope["farm_id"],asset_id=scope["asset_id"])
        if in_scope(doc,dict(scope,analysis_window=dict(start=q["start"])),q["start"]):
            docs.append(doc)
    return {"texts":BM25(docs).search(state["question"],top_k=5)}


def render(state):
    r=state["result"]
    intent=state["intent"]
    refs=[]
    if intent=="unsupported":
        text="仅能复核当前历史片段的相似度、工况差异及已发生的续段。无法据此确认故障或预知当前窗口的未来。"
    elif not r["matches"]:
        text=r["reason"]+"。实际返回 0 段，无可核对的历史续段。"
    elif intent=="follow":
        parts=[]
        for f in state["following"]:
            refs.extend([f["source"],f["evidence_id"]])
            parts.append(f'{f["source"]} 的后续 {f["evidence_id"]} 为 '+
                         " → ".join("缺测" if v is None else f"{v:.4f}" for v in f["power"]))
        text="每十分钟一格。"+"。".join(parts)+"。仅为这些历史片段的后续实测。"
    else:
        m=r["matches"][0]
        refs=["Q",m["evidence_id"]]
        dims="功率和风速" if r["scope"]["channels"]=="both" else "功率"
        text=(f'同文件有 {r["counts"]["candidates"]} 个合格候选，返回 {len(r["matches"])} 段。'
              f'按{dims}的 12 段标准化均值与统计量召回，再按受限 DTW 形状距离和统计距离重排。'
              f'W1 的 DTW 距离 {m["dtw"]:.4f}，综合距离 {m["score"]:.4f}，越小越接近。')
        for doc in state["texts"][:3 if intent=="diff" else 1]:
            refs.extend([doc["source"],doc["doc_id"]])
            text+=doc["text"]+"。"
        text+="状态不参与排序。相似形态不能证明工况或故障相同。"
    return dict(answer=text,refs=list(dict.fromkeys(refs)))


@lru_cache(maxsize=1)
def workflow():
    graph=StateGraph(Turn)
    prev=START
    for key,func in [("gate",route),("retrieve",retrieve),("render",render)]:
        graph.add_node(key,func)
        graph.add_edge(prev,key)
        prev=key
    graph.add_edge(prev,END)
    return graph.compile()


def ask(**inputs):
    with tracing_context(enabled=False):
        result=workflow().invoke(dict(texts=[],**inputs))
    return {k:result[k] for k in ("answer","refs","texts","following","intent")}
