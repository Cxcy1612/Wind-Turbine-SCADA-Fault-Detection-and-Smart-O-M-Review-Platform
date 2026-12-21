"""独立验收清单与全事件回归。只统计程序表现、可机械核查的约束及调用成本。"""
import json
from collections import Counter
from datetime import datetime
from statistics import mean
from time import perf_counter

import numpy as np

from src.agent.config import AgentConfig
from src.agent.graph import Workflow
from src.evidence.repository import Repository
from src.paths import PROJECT

DIALOG = ["帮我分析 Event 58。","它为什么需要人工复核？","哪个传感器异常最明显？",
          "这个传感器的物理意义是什么？","再分析一下 Event 36。"]
FUSION = ("integrated_final_status","three_source_relationship","three_source_explanation")


def save(path,data):
    with path.open("x",encoding="utf8") as f:
        json.dump(data,f,ensure_ascii=False,indent=2,allow_nan=False)


def profile(rows):
    times = [r["latency_ms"] for r in rows]
    totals = Counter()
    for r in rows:
        totals.update(r["stats"])
    calls = totals["tool_calls"]
    return dict(n=len(rows),execution_status=dict(Counter(r["execution_status"] for r in rows)),
        stop_reasons=dict(Counter(r["stop_reason"] for r in rows)),mean_ms=mean(times),
        p95_ms=float(np.percentile(times,95)),mean_calls=calls/len(rows),
        valid_argument_rate=totals["valid_arguments"]/calls if calls else None,totals=dict(totals))


def checks(sample, state):
    """设计者给出的接口断言。未使用 RAG 开发候选或预留题目作为正确答案。"""
    tests = dict(intent=state["intent"]==sample["intent"],
                 tools=[h["tool_name"] for h in state["tool_history"]]==sample["tools"],
                 content=all(t in state["final_answer"] for t in sample.get("contains",[])),
                 allowed=not any(set(t["rejected"]) & {h["chunk_id"] for h in state["knowledge_evidence"]}
                                 for t in state["retrieval"]))
    for label,key in (("fusion","model_status"),("stop","stop_reason"),("status","evidence_status")):
        if label in sample:
            tests[label] = state[key]==sample[label]
    if "doc" in sample:
        tests["doc"] = sample["doc"] in {h["doc_id"] for h in state["knowledge_evidence"]}
    return tests


def evaluate():
    out = PROJECT/"reports/phase4a"/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    out.mkdir(parents=True)
    print(out,flush=True)
    start = perf_counter()
    workflow = Workflow(AgentConfig(log_dir=out/"traces"))
    setup_ms = (perf_counter()-start)*1000
    (out/"workflow.mmd").write_text(workflow.mermaid(),encoding="utf8")
    save(out/"functions.json",[spec.function_schema() for spec in workflow.specs.values()])
    samples = json.loads((PROJECT/"evaluation/workflow_phase4a.json").read_text(encoding="utf8"))
    results = []
    for sample in samples:
        state = workflow.run(sample["question"],sample.get("event"),"case-"+sample["id"])
        state["checks"] = checks(sample,state)
        results.append(state)
        print(sample["id"],state["stop_reason"],[k for k,v in state["checks"].items() if not v],flush=True)
        save(out/(sample["id"]+".json"),state)
    dialog = []
    for i,question in enumerate(DIALOG):
        dialog.append(workflow.run(question,session_id="dialog-A"))
        if i==0:
            other = workflow.run(DIALOG[1],session_id="dialog-B")
    isolated = dict(new_session=other["execution_status"]=="needs_input" and not other["model_evidence"],
                    followup=dialog[1]["event_id"]=="58" and dialog[1]["model_conflict"],
                    sensor=dialog[2]["sensor_evidence"]["top_sensors"][0]["feature"]==
                           dialog[3]["sensor"]=="sensor_140_std",
                    switched=dialog[-1]["event_id"]=="36" and not dialog[-1]["memory"]["sensor"]
                    and "sensor_140" not in json.dumps(dialog[-1],ensure_ascii=False))
    save(out/"sessions.json",dict(turns=dialog,other=other,checks=isolated))
    archive = Repository().index("fusion")
    rows = []
    for key,source in archive.items():
        state = workflow.run("请分析这个事件",key,"regression")
        fusion = state["model_evidence"].get("fusion_result",{})
        compare = {k:fusion.get(k)==source[k] for k in FUSION}
        conflict = "conflict" in source["three_source_relationship"]
        row = {k:state[k] for k in ("run_id","event_id","execution_status","evidence_status","model_status",
               "requires_human_review","model_conflict","stop_reason","stats","latency_ms","tool_history")}
        rows.append(dict(row,match=compare,original_conflict=conflict,fusion=fusion))
        if len(rows)%10==0:
            print("regression",len(rows),flush=True)
    save(out/"regression.json",rows)
    conflicts = [r for r in rows if r["original_conflict"]]
    insufficient = [r for r,t in zip(results,samples) if t.get("status")=="insufficient_evidence"]
    report = dict(scope="历史复核，设计者预设断言，不是独立人工标注，不报告正式正确率",
                  subsequent_requests=profile(results[1:]),
                  setup_ms=setup_ms,first_request_ms=results[0]["latency_ms"],
                  scenarios=profile(results),constraints_passed=sum(all(r["checks"].values()) for r in results),
                  failed_constraints={t["id"]:r["checks"] for t,r in zip(samples,results) if not all(r["checks"].values())},
                  insufficient_expected=len(insufficient),
                  insufficient_detected=sum(r["evidence_status"]=="insufficient_evidence" for r in insufficient),
                  sessions=isolated,regression=profile(rows),fusion_equal=sum(all(r["match"].values()) for r in rows),
                  fusion_by_field={k:sum(r["match"][k] for r in rows) for k in FUSION},
                  distribution=dict(Counter(r["model_status"] for r in rows)),
                  conflicts=len(conflicts),conflicts_retained=sum(r["model_conflict"] and r["requires_human_review"]
                       and r["evidence_status"]=="conflicting_evidence" for r in conflicts))
    save(out/"summary.json",report)
    print(json.dumps(report,ensure_ascii=False,indent=2))
    if (report["failed_constraints"] or not all(isolated.values()) or len(rows)!=58 or
            report["fusion_equal"]!=58 or report["conflicts_retained"]!=len(conflicts)):
        raise SystemExit(1)


if __name__=="__main__":
    evaluate()
