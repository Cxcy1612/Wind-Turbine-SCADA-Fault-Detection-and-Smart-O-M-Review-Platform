"""独立离线对照。没有远端开关，只运行原规则图及两组 Mock，三组共享同一份问题和权限。"""
from collections import Counter
from datetime import datetime
import json
from statistics import mean

import numpy as np
from src.agent.config import AgentConfig
from src.agent.llm_graph import build_workflow
from src.llm.config import LLMConfig
from src.evidence.repository import Repository
from src.paths import PROJECT
from evaluate_agent_workflow import FUSION,save

GROUPS={"A":"rule","B":"llm_report","C":"llm_agent"}
DIALOG=["帮我分析 Event 58。","它为什么需要人工复核？","哪个传感器异常最明显？",
        "这个传感器有什么物理意义？","这种情况能够直接证明设备故障吗？",
        "再分析一下 Event 36。","数据间断是否能够证明停机？"]
UNAVAILABLE="unavailable"


def inspect_case(case,s):
    """允许聚合及合法的分步路径，约束检验不把工具序列相等视作任务正确。"""
    assertions={"answer_present":bool(s["final_answer"])}
    for label,key in (("fusion","model_status"),("stop","stop_reason"),("status","evidence_status")):
        if label in case:
            assertions[label]=s[key]==case[label]
    if "doc" in case:
        assertions["document"]=case["doc"] in {h["doc_id"] for h in s["knowledge_evidence"]}
    if case.get("contains"):
        assertions["fragments"]=all(t in s["final_answer"] for t in case["contains"])
    return assertions


def citations(s):
    """只检验引用可以定位到允许的来源。无法代替专家对语义支持程度的判定。"""
    valid={h["chunk_id"] for h in s["knowledge_sources"]}
    denied={cid for r in s["retrieval"] for cid in r["rejected"]}
    cited=s.get("citations",{})
    if not cited:
        return [cid in valid-denied for cid in valid if cid in s["final_answer"]]
    result=[]
    for ref,source in cited.items():
        if ref.startswith("K"):
            ok=source in valid-denied
        elif ref=="E7":
            ok=source in s["sensor_evidence"].get("description",{}).get("evidence_source",{})
        elif ref=="E6":
            ok=bool(s["gap_source"] and s["time_gaps"])
        else:
            ok=source in s["model_evidence"].get("evidence_source",{})
        result.append(ok and f"[{ref}]" in s["final_answer"])
    return result


def reviewed_metrics(rows,reviews=None):
    """人工验收按 run_id 逐条绑定。缺标注时不以程序成功、路径重合或自动断言推断任务完成。"""
    pending=dict(task_completion_rate=UNAVAILABLE,tool_selection_accuracy=UNAVAILABLE,
                 semantic_citation_accuracy=UNAVAILABLE,false_rejection_rate=UNAVAILABLE)
    if not reviews or not rows:
        return pending
    done,tools,refused=[],[],[]
    correct=total=0
    for row in rows:
        annotation=reviews.get(row["run_id"])
        if not annotation or annotation.get("independently_reviewed") is not True:
            return pending
        if any(type(annotation.get(k)) is not bool for k in ("completed","answerable","refused")):
            raise ValueError("任务、可回答性和拒答需要独立的布尔标注")
        # 一题可以同时接受聚合调用、分步调用和经审核的其他有效路径，空路径写作 [[]]。
        paths=annotation.get("accepted_paths")
        if not isinstance(paths,list) or not paths or not all(isinstance(p,list) and
                all(isinstance(t,str) for t in p) for p in paths):
            raise ValueError("缺少经独立审核的工具路径")
        tools.append([t["tool_name"] for t in row["tool_history"]] in paths)
        done.append(annotation["completed"])
        if annotation["answerable"]:
            refused.append(annotation["refused"])
        support=annotation.get("citation_support")
        if not isinstance(support,list) or any(type(v) is not bool for v in support):
            raise ValueError("请逐项审核引用能否支持对应陈述")
        correct+=sum(support)
        total+=len(support)
    return dict(task_completion_rate=mean(done),tool_selection_accuracy=mean(tools),
                semantic_citation_accuracy=correct/total if total else UNAVAILABLE,
                false_rejection_rate=mean(refused) if refused else UNAVAILABLE)


def metrics(rows,reviews=None):
    counters=Counter()
    for r in rows:
        counters.update(r["stats"])
    n=counters["tool_calls"]
    times=[x["latency_ms"] for x in rows]
    checks=[ok for row in rows for ok in citations(row)]
    tokens=[r.get("usage",{}).get("total_tokens") if r.get("provider")=="deepseek" else None for r in rows]
    return dict(n=len(rows),returned=len(rows),execution_status=dict(Counter(r["execution_status"] for r in rows)),
        calls=dict(counters),arguments_valid=counters["valid_arguments"]/n if n else None,
        redundant_call_rate=counters["duplicates"]/n if n else None,mean_calls=n/len(rows),
        reference_checks=len(checks),references_locatable=sum(checks),citation_traceability=mean(checks) if checks else None,
        mean_ms=mean(times),p95_ms=float(np.percentile(times,95)),
        protocol_calls=sum(r.get("usage",{}).get("llm_calls",0) for r in rows),
        fallbacks=sum(len(r.get("fallback_reasons",[])) for r in rows),
        mean_tokens=mean(tokens) if all(type(t) is int for t in tokens) else UNAVAILABLE,
        **reviewed_metrics(rows,reviews))


def evaluate():
    out=PROJECT/"reports/phase4b"/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out.mkdir(parents=True)
    print(out,flush=True)
    samples=json.loads((PROJECT/"evaluation/workflow_phase4a.json").read_text(encoding="utf8"))
    archive=Repository().index("fusion")
    summary=dict(scope="仅限本地历史复核，B/C 使用离线协议替身，未执行真实 API 实验",
                 paid_calls=0,real_llm_tests=0,groups={})
    workflows={}
    for arm,mode in GROUPS.items():
        folder=out/arm
        folder.mkdir()
        w=build_workflow(mode,AgentConfig(log_dir=folder/"traces"),LLMConfig(provider="mock"))
        workflows[arm]=w
        (folder/"workflow.mmd").write_text(w.mermaid(),encoding="utf8")
        cases=[]
        for sample in samples:
            result=w.run(sample["question"],sample.get("event"),session_id="case-"+sample["id"])
            result["constraints"]=inspect_case(sample,result)
            cases.append(result)
            save(folder/(sample["id"]+".json"),result)
        turns=[w.run(q,session_id="dialog") for q in DIALOG]
        other=w.run(DIALOG[1],session_id="other")
        save(folder/"sessions.json",dict(turns=turns,other=other))
        failed=[t["id"] for t,s in zip(samples,cases) if not all(s["constraints"].values())]
        summary["groups"][arm]=dict(mode=mode,scenarios=metrics(cases),failed_constraints=failed,
            sessions=dict(isolated=other["execution_status"]=="needs_input" and not other["model_evidence"],
                reference=turns[3]["sensor"]=="sensor_140_std",switched=turns[5]["event_id"]=="36"
                and not turns[5]["memory"].get("sensor"),proof=turns[4]["evidence_status"],
                gap=turns[-1]["evidence_status"]))
        print(arm,"scenario constraints failed",failed,flush=True)
    # 轮换先后次序，避免把同一进程内共享的推理缓存收益都给某一组。
    groups={k:[] for k in GROUPS}
    for i,(event,source) in enumerate(archive.items()):
        for slot in range(3):
            arm="ABC"[(i+slot)%3]
            s=workflows[arm].run("请分析这个事件",event,session_id="regression")
            fusion=s["model_evidence"].get("fusion_result",{})
            s["fusion_matches"]={field:fusion.get(field)==source[field] for field in FUSION}
            s["conflict_expected"]="conflict" in source["three_source_relationship"]
            groups[arm].append(s)
        if (i+1)%10==0:
            print("events",i+1,flush=True)
    for arm,rows in groups.items():
        r=metrics(rows)
        conflict=[s for s in rows if s["conflict_expected"]]
        r.update(fusion_matches=sum(all(s["fusion_matches"].values()) for s in rows),
                 conflict_expected=len(conflict),conflict_preserved=sum(s["model_conflict"] and
                 s["requires_human_review"] and s["evidence_status"]=="conflicting_evidence" for s in conflict),
                 generated=dict(Counter(s.get("generation","rule") for s in rows)))
        r["fusion_consistency"]=r["fusion_matches"]/len(rows)
        r["conflict_retention"]=r["conflict_preserved"]/len(conflict) if conflict else UNAVAILABLE
        summary["groups"][arm]["regression"]=r
        save(out/arm/"regression.json",[{k:v for k,v in s.items() if k in (
            "event_id","run_id","stats","fusion_matches","conflict_expected","model_conflict","model_status",
            "knowledge_status","evidence_status","requires_human_review","stop_reason","execution_status",
            "latency_ms","citations","usage","generation","fallback_reasons","tool_history")} for s in rows])
        print(arm,r,flush=True)
    save(out/"summary.json",summary)
    for a,v in summary["groups"].items():
        r=v["regression"]
        sessions=v["sessions"]
        if (r["n"]!=58 or r["fusion_matches"]!=58 or r["conflict_expected"]!=r["conflict_preserved"] or
                r["execution_status"]!={"completed":58} or r["fallbacks"] or r["citation_traceability"]!=1
                or v["failed_constraints"] or not all(sessions[k] for k in ("isolated","reference","switched"))
                or sessions["gap"]!="insufficient_evidence" or (a!="A" and sessions["proof"]=="sufficient")):
            raise SystemExit(1)


if __name__=="__main__":
    evaluate()
