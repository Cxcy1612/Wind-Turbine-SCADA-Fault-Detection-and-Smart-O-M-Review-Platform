"""Phase 4B.4.3 离线配对实验。只允许 Mock + 本地 BM25，不能用于估计真实模型通过率。"""
import json
from collections import Counter
from datetime import datetime
from statistics import mean
from tempfile import TemporaryDirectory
from pathlib import Path
from unittest.mock import patch

from src.agent.config import AgentConfig
from src.agent.llm_graph import build_workflow
from src.evidence.repository import Repository
from src.llm.base import decode
from src.llm.config import LLMConfig
from src.llm.context import evidence, knowledge, knowledge_text
from src.llm.knowledge_claims import supported_relations
from src.llm.mock_client import MockClient, function, response, mock_report
from src.llm.prompts import REPORT_PROMPT
from src.paths import PROJECT
from src.tools import get_fusion_result

QUESTION="结合知识库，为什么重构误差只能作为异常线索，不能直接确认设备故障？"
KEYWORDS="自编码器 重构误差 异常线索 模型预警"
MODES=("legacy","structured")


class PairedMock(MockClient):
    """仅固定实验输入和同批取证，确保两种报告协议拿到相同 E/K，不改变线上调度。"""
    def complete(self,payload,timeout):
        messages=payload["messages"]
        ctx=decode(messages[1]["content"])
        if payload.get("tools"):
            if any(m["role"]=="tool" for m in messages):
                return response({"action":"finish"})
            return response(calls=[
                function("get_event_evidence",dict(event_id=ctx["event_id"]),"event"),
                function("search_knowledge_base",dict(query=KEYWORDS,mode="bm25",top_k=5),"knowledge")])
        if messages[0]["content"].endswith(REPORT_PROMPT):
            # 基线也实际描述检测分支及知识关系，不用一句通用建议代替回放。
            report=mock_report(ctx)
            phrases=ctx["knowledge_anchors"]
            report["analysis"]="。".join([*ctx["report_anchors"].values(),
                                         *(items[0] for items in phrases.values())])+"。"
            report["citations"]=list(ctx["model_and_sensor_evidence"])+list(phrases)
            return response(report)
        return super().complete(payload,timeout)


def measure(s, original):
    u=s["usage"]
    validated=[r["validation_passed"] for r in s["validation_records"]]
    refs={k:v["chunk_id"] for k,v in knowledge(s).items()}
    used={k:v for k,v in s["citations"].items() if k.startswith("K")}
    # 固定问题包含两个知识关系。除检查编号存在，还逐项核对其实际可见内容和最终呈现。
    supported=supported_relations(s)
    present={rule.name for k in used for rule in supported.get(k,())
             if rule.suggestion in s["final_answer"] and used[k] in s["final_answer"]}
    complete={"reconstruction_clue","warning_distinction"}<=present
    facts=s["model_evidence"]
    return dict(run_id=s["run_id"],generation=s["generation"],first_pass=bool(validated and validated[0]),
                validated=validated,errors=s["answer_errors"],provenance=s["report_provenance"],
                fusion_equal=(facts["fusion_result"]==original and s["model_status"]==original["integrated_final_status"]
                              and original["integrated_final_status"] in s["final_answer"]),
                cited_knowledge=used,bindings_valid=complete and all(refs.get(k)==v for k,v in used.items()),
                **{k:u[k] for k in ("api_attempts","llm_calls","regenerations","fallbacks",
                                     "total_tokens","total_latency_ms","tool_calls","rag_calls")})


def compare(cfg):
    agents={m:build_workflow("llm_agent",cfg,LLMConfig(report_mode=m),PairedMock()) for m in MODES}
    records=[]
    for i,event in enumerate(sorted(Repository().index("fusion"),key=int)):
        original=get_fusion_result(event)["fusion_result"]
        # 交替先后顺序，避免总由同一组承担首次读取成本。
        runs={m:agents[m].run(QUESTION,event) for m in (MODES if i%2==0 else MODES[::-1])}
        a,b=(runs[m] for m in MODES)
        def inputs(s):
            return dict(query=s["user_query"],model=s["model_evidence"],e=evidence(s),k=knowledge_text(s),
                        knowledge_map={k:h["chunk_id"] for k,h in knowledge(s).items()},
                        conflict=s["model_conflict"],review=s["requires_human_review"],gap=s["gap_risk"])
        left,right=inputs(a),inputs(b)
        row=dict(event_id=event,status=original["integrated_final_status"],conflict=a["model_conflict"],
                 warning=evidence(a)["E3"]["pre_window_warning_detected"],gap_risk=a["gap_risk"],
                 equal_inputs=left==right,knowledge_map=left["knowledge_map"])
        for mode,s in runs.items():
            row[mode]=measure(s,original)
            if event in {"36","58"}:
                row[mode]["example"]=s["final_answer"]
        records.append(row)
    stats=dict(events=len(records),equal_inputs=sum(r["equal_inputs"] for r in records),
               status=Counter(r["status"] for r in records),conflicts=sum(r["conflict"] for r in records))
    for m in MODES:
        rows=[r[m] for r in records]
        summary={k:sum(r[k] for r in rows) for k in ("first_pass","fusion_equal","bindings_valid",
                                                     "api_attempts","regenerations","fallbacks")}
        summary.update(mean_ms=round(mean(r["total_latency_ms"] for r in rows),2),
                       generation=Counter(r["generation"] for r in rows))
        stats[m]=summary
    return dict(kind="synthetic_paired_mock_local_evidence_bm25",question=QUESTION,
                keywords=KEYWORDS,stats=stats,events=records)


if __name__=="__main__":
    with TemporaryDirectory() as tmp, patch("http.client.HTTPSConnection") as remote:
        result=compare(AgentConfig(log_dir=Path(tmp),retrieval_mode="bm25"))
        remote.assert_not_called()
    dest=PROJECT/"reports"/"phase4b43"/datetime.now().strftime("%Y%m%d_%H%M%S_%f")
    dest.mkdir(parents=True)
    with (dest/"paired.json").open("x",encoding="utf8") as file:
        json.dump(result,file,ensure_ascii=False,indent=2,allow_nan=False)
    print(dest.relative_to(PROJECT).as_posix(),result["stats"])
    stats=result["stats"]
    if (stats["events"]!=58 or stats["equal_inputs"]!=stats["events"]
            or any(stats[m][key]!=stats["events"] for m in MODES
                   for key in ("first_pass","fusion_equal","bindings_valid"))
            or any(stats[m][key] for m in MODES for key in ("api_attempts","fallbacks","regenerations"))):
        raise SystemExit("离线对照未全部通过，请检查逐事件结果")
