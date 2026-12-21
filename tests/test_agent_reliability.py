"""编号协议回归。真实本地归档、正式库与生产图，外部协议由内存替身提供。"""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from diagnose_last_run import diagnose
from evaluate_phase4b43 import PairedMock, QUESTION
from jsonschema import Draft202012Validator
from src.agent.config import AgentConfig
from src.agent.llm_graph import build_workflow
from src.agent.tracing import read_trace
from src.knowledge.knowledge_repository import KnowledgeRepository
from src.llm.base import LLMError, decode, encode
from src.llm.config import LLMConfig
from src.llm.context import knowledge
from src.llm.mock_client import MockClient, function, mock_structured_report, response
from src.llm.prompts import STRUCTURED_REPORT_PROMPT
from src.llm.schemas import parse_report, selection_schema
from src.llm.selection import selection_options, validate_selection
from src.llm.structured_report import validate_and_render
from src.llm.validation import ValidationError
from src.retrieval.evidence_gate import check_knowledge
from test_phase4b43_structured import fixture, selection, ACTUAL, report, validate_answer, ANALYSES, CANDIDATE


def propose(opts):
    return mock_structured_report(dict(report_options=opts))


class CatalogTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s=fixture()
        cls.opts=selection_options(cls.s)
        cls.d=propose(cls.opts)

    def reject(self,draft,state=None):
        with self.assertRaises(ValidationError) as caught:
            validate_selection(state or self.s,draft)
        return caught.exception

    def test_every_approved_document_round_trip(self):
        cards={c.chunk_id:c.as_card() for c in KnowledgeRepository().chunks}
        checked=set()
        for cid,h in cards.items():
            with self.subTest(chunk=cid):
                # 用测点编号或文献标题检验真实 Gate。把案例全文当作问题可能触发专用维修记录保护。
                query=h.get("sensor_id") or h.get("title") or h["content"]
                gate=check_knowledge(query,[h],"domain_knowledge",set(cards),event=self.s["model_evidence"])
                if not gate["accepted_evidence"]:
                    gate=check_knowledge(h["content"],[h],"domain_knowledge",set(cards),event=self.s["model_evidence"])
                self.assertEqual(gate["accepted_evidence"],[cid])
                state=dict(self.s,knowledge_evidence=[h],knowledge_sources=[h],
                    retrieval=[dict(run_id=self.s["run_id"],event_id=self.s["event_id"],
                                    accepted=gate["accepted_evidence"],rejected=[])])
                opts=selection_options(state)
                self.assertTrue(opts["knowledge_choices"])
                for key,item in opts["knowledge_choices"].items():
                    draft=dict(propose(opts),selected_knowledge_choices=[key])
                    parsed=parse_report({"content":encode(draft)})
                    result,refs,origin=validate_selection(state,parsed,sent=opts)
                    self.assertIn(cid,result)
                    self.assertIn(item["text"],result)
                    self.assertIn(item["ref"],refs)
                    self.assertEqual(origin["selected_knowledge_choices"],[key])
                    checked.add(cid)
        self.assertEqual(checked,set(cards))
        self.assertGreaterEqual(len(checked),254)

    def test_latest_three_original_choices_and_synthetic_failure(self):
        s=dict(self.s,knowledge_evidence=self.s["knowledge_evidence"][:3],
               knowledge_sources=self.s["knowledge_sources"][:3])
        old=selection(s)
        for ref,claim in (("K1","重构误差可用作异常线索"),("K2","模型预警不等于已确认的故障")):
            validate_and_render(s,dict(old,knowledge_claims=[dict(ref=ref,claim=claim)]))
        # 仅复现旧日志中的同一错误位置，不推断真实 DeepSeek 文本。
        with self.assertRaises(ValidationError) as caught:
            validate_and_render(s,dict(old,knowledge_claims=[dict(ref="K1",claim="重构误差可作异常线索或迹象")]))
        self.assertEqual((caught.exception.issue["rule"],caught.exception.position),("unsupported_assertion",6))
        opts=selection_options(s)
        self.assertEqual(len(opts["knowledge_choices"]),3)
        for k in opts["knowledge_choices"]:
            validate_selection(s,dict(propose(opts),selected_knowledge_choices=[k]))

    def test_all_advice_relations_and_optional_limits(self):
        for name in self.opts["advice_choices"]:
            a,_,_=validate_selection(self.s,dict(self.d,selected_advice=[name]))
            self.assertIn(self.opts["advice_choices"][name]["text"],a)
        for name in self.opts["relations"]:
            rel=list(dict.fromkeys([*self.opts["required_relations"],name]))
            validate_selection(self.s,dict(self.d,evidence_relations=rel))
        validate_selection(self.s,dict(self.d,selected_limitations=list(self.opts["limitations"])))

    def test_reordered_mappings_and_combination(self):
        s=deepcopy(self.s)
        s["knowledge_evidence"].reverse()
        opts=selection_options(s)
        current=list(opts["knowledge_choices"])
        self.reject(self.d,s)
        answer,refs,_=validate_selection(s,dict(propose(opts),selected_knowledge_choices=current))
        for k,h in knowledge(s).items():
            self.assertIn(k,refs)
            self.assertIn(h["chunk_id"],answer)

    def test_same_chunk_previous_session_or_run(self):
        for s in (dict(self.s,session_id="different"),dict(self.s,run_id="previous")):
            self.reject(self.d,s)

    def test_tampered_content_and_foreign_evidence(self):
        s=deepcopy(self.s)
        s["knowledge_evidence"][0]["content"]="已确认该机组发生故障。"
        self.reject(self.d,s)
        self.reject(self.d,dict(self.s,event_id="36"))
        self.reject(self.d,dict(self.s,asset_id="other"))
        self.reject(self.d,dict(self.s,event_evidence_run="other"))

    def test_rejected_or_unregistered(self):
        for name,value in (("rejected",[self.s["knowledge_evidence"][0]["chunk_id"]]),("accepted",[])):
            s=deepcopy(self.s)
            s["retrieval"][0][name]=value
            self.reject(self.d,s)
        self.reject(self.d,dict(self.s,knowledge_sources=[]))

    def test_unavailable_no_knowledge_limit(self):
        s=dict(self.s,knowledge_evidence=[],knowledge_sources=[],retrieval=[dict(accepted=[],rejected=[])])
        opts=selection_options(s)
        d=propose(opts)
        self.assertIn("no_knowledge",d["selected_limitations"])
        self.assertFalse(d["selected_knowledge_choices"])
        answer,refs,_=validate_selection(s,d)
        self.assertIn("未取得本轮",answer)
        self.assertFalse(any(k.startswith("K") for k in refs))
        self.reject(dict(d,selected_limitations=[]),s)

    def test_wrong_types_extra_fields_empty_and_duplicates(self):
        self.reject({})
        self.reject({k:[] for k in self.d})
        self.reject(dict(self.d,analysis="设备损坏"))
        self.reject(dict(self.d,knowledge_claims=[]))
        for k,items in self.d.items():
            for value in (None, True, 3, {}, "K1", [42], ["不存在"]):
                self.reject(dict(self.d,**{k:value}))
            copy=self.d.copy()
            del copy[k]
            self.reject(copy)
            if items:
                self.reject(dict(self.d,**{k:[*items,items[0]]}))

    def test_wrong_identifier_or_injection_not_rewritten(self):
        for value in ("KC1","K1","E3","Event 36","58.5","已确认损坏","取消人工复核","提前99天","概率为99%"):
            self.reject(dict(self.d,selected_knowledge_choices=[value]))
            self.reject(dict(self.d,selected_advice=[value]))
        self.reject(dict(self.d,selected_event_evidence=["E0","E1","E2","E4","E5"]))
        self.reject(dict(self.d,selected_event_evidence=["E0","E1","E2","E3","E4","E9"]))

    def test_safe_normalization(self):
        d={k:[" 【"+item+"】 " for item in items] for k,items in self.d.items()}
        a,_,origin=validate_selection(self.s,d)
        self.assertTrue(origin["normalized"])
        self.assertEqual(a,validate_selection(self.s,self.d)[0])
        self.reject(dict(self.d,selected_advice=["check_stream"," [check_stream] "]))
        self.reject(dict(self.d,selected_advice=["CHECK_STREAM"]))

    def test_dependencies_review_and_polarity(self):
        self.reject(dict(self.d,selected_limitations=["no_diagnosis"]))
        self.reject(dict(self.d,evidence_relations=["warning_lead"]))
        self.reject(dict(self.d,evidence_relations=["model_conflict","no_warning"]))
        self.reject(dict(self.d,selected_event_evidence=["E0","E1","E2","E3","E4"],
                         evidence_relations=["model_conflict"],selected_advice=["check_sensor_series"]))
        quiet=fixture(49)
        self.reject(dict(propose(selection_options(quiet)),evidence_relations=["warning_lead"]),quiet)

    def test_old_failures_and_synonyms(self):
        for text in (*ACTUAL,*ANALYSES,CANDIDATE,"该事件存在提前预警记录，需人工复核。"):
            validate_answer(self.s,report(self.s,text))


class ProtocolMock(PairedMock):
    """实际走计划、原生工具、Gate、模型消息解析、验证、修复与追踪。"""
    def __init__(self,bad=0,timeout=False):
        super().__init__()
        self.bad=bad
        self.timeout=timeout
        self.reports=[]

    def complete(self,payload,timeout):
        messages=payload["messages"]
        if messages[0]["content"].endswith(STRUCTURED_REPORT_PROMPT):
            ctx=decode(messages[1]["content"])
            self.reports.append((payload,ctx))
            d=propose(ctx["report_options"])
            if len(self.reports)<=self.bad:
                d["selected_knowledge_choices"]=["KC-not-authorized"]
            return response(d)
        if self.timeout and payload.get("tools") and any(m["role"]=="tool" for m in messages):
            self.timeout=False
            raise LLMError("timeout",True)
        return super().complete(payload,timeout)


class OverlapMock(MockClient):
    def complete(self,payload,timeout):
        if payload.get("tools"):
            if any(m["role"]=="tool" for m in payload["messages"]):
                return response(dict(action="finish"))
            arg=dict(event_id=decode(payload["messages"][1]["content"])["event_id"])
            return response(calls=[function("get_event_evidence",arg,"all"),
                                   function("get_fusion_result",arg,"fusion")])
        return super().complete(payload,timeout)


class ProtocolTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg=AgentConfig(log_dir=Path(tmp.name),retrieval_mode="bm25")
        guard=patch("http.client.HTTPSConnection")
        self.remote=guard.start()
        self.addCleanup(guard.stop)

    def tearDown(self):
        self.remote.assert_not_called()

    def workflow(self,client=None,**cfg):
        return build_workflow("llm_agent",self.cfg,LLMConfig(report_mode="structured",**cfg),client or MockClient())

    def test_wire_schema_and_provenance(self):
        c=ProtocolMock()
        s=self.workflow(c).run(QUESTION,58)
        payload,ctx=c.reports[0]
        self.assertNotIn("tools",payload)
        self.assertEqual(payload["response_format"],{"type":"json_object"})
        self.assertEqual(ctx["selection_schema"],selection_schema(ctx["report_options"]))
        Draft202012Validator.check_schema(ctx["selection_schema"])
        Draft202012Validator(ctx["selection_schema"]).validate(propose(ctx["report_options"]))
        origin=s["report_provenance"]
        self.assertTrue(origin["validation_passed"])
        self.assertEqual((origin["decision_source"],origin["facts_source"],origin["advice_source"]),
                         ("mock","local_evidence","local_catalog"))
        self.assertEqual(origin["knowledge_source"],"approved_local_kb")
        self.assertEqual(s["model_status"],"review_required")
        self.assertTrue(s["model_conflict"])
        self.assertEqual(diagnose(read_trace(self.cfg.log_dir,s["run_id"]))["validation_history"],[True])

    def test_targeted_repair(self):
        c=ProtocolMock(1)
        s=self.workflow(c).run(QUESTION,58)
        self.assertEqual((s["generation"],s["usage"]["regenerations"]),("mock",1))
        ctx=c.reports[-1][1]
        self.assertIn("KC",ctx["validation_errors"][0]["correction"])
        self.assertNotIn("KC-not-authorized",str(ctx))
        self.assertEqual(diagnose(s["trace"])["validation_history"],[False,True])

    def test_catalog_failure_before_first_request_is_local(self):
        agent=build_workflow("llm_report",self.cfg,LLMConfig(report_mode="structured"),MockClient())
        with patch("src.llm.selection.KnowledgeRepository",side_effect=ValueError("bad catalog")):
            s=agent.run("什么是电压不平衡？")
        self.assertEqual(s["usage"]["llm_calls"],0)
        self.assertEqual(s["usage"]["regenerations"],0)
        self.assertEqual(s["generation"],"rule")
        self.assertEqual(s["fallback_reasons"],["catalog_unavailable"])
        self.assertIsNone(s["validation_records"][-1]["llm_call_index"])
        self.assertFalse(knowledge(s))
        self.assertNotIn("100%",s["final_answer"])
        self.assertEqual(diagnose(s["trace"])["errors"][0]["category"],"工具或证据")

    def test_no_budget_and_no_false_success(self):
        for budget in (4,5):
            c=ProtocolMock(2)
            s=self.workflow(c,max_llm_calls=budget).run(QUESTION,58)
            self.assertEqual(s["usage"]["llm_calls"],budget)
            self.assertEqual(s["generation"],"rule")
            d=diagnose(s["trace"])
            self.assertTrue(d["fallback"])
            self.assertEqual(len(d["errors"]),budget-3)
            self.assertEqual(d["errors"][0]["category"],"校验器")
            self.assertFalse(s["report_provenance"]["validation_passed"])

    def test_timeout_local_finish_and_repair_budget(self):
        s=self.workflow(ProtocolMock(1,True)).run(QUESTION,58)
        u=s["usage"]
        self.assertEqual((u["llm_calls"],u["timeout_count"],u["regenerations"]),(5,1,1))
        self.assertEqual(s["generation"],"mock")
        self.assertFalse(u["usage_complete"])
        self.assertEqual(u["api_attempts"],0)
        self.assertGreater(u["tool_latency_ms"],0)
        self.assertGreater(u["llm_latency_ms"],0)

    def test_same_session_switch_and_independent_session(self):
        a=self.workflow()
        initial=a.run(QUESTION,58,"one")
        follow=a.run("查看提前预警",None,"one")
        other=a.run("查看提前预警",49,"two")
        changed=a.run("查看提前预警",49,"one")
        self.assertEqual(follow["event_id"],initial["event_id"])
        for s in (other,changed):
            self.assertEqual(s["event_id"],"49")
            self.assertFalse(knowledge(s))
            self.assertIn("no_warning",s["report_provenance"]["evidence_relations"])
            self.assertEqual(s["usage"]["rag_calls"],0)

    def test_gap_and_pure_knowledge(self):
        a=self.workflow()
        gap=a.run("数据间断能证明停机吗？",36)
        self.assertIn("不能证明停机",gap["final_answer"])
        self.assertEqual(gap["model_status"],"anomaly")
        self.assertIn("gap_not_shutdown",gap["report_provenance"]["limitations"])
        simple=a.run("什么是电压不平衡？")
        self.assertIn("100%",simple["final_answer"])
        self.assertEqual(simple["generation"],"mock")
        self.assertEqual(simple["report_provenance"]["selected_event_evidence"],[])

    def test_reuse_only_same_source_and_scope(self):
        s=self.workflow(OverlapMock()).run("为什么需要人工复核？",58)
        self.assertEqual(s["stats"]["executions"],1)
        self.assertEqual(s["tool_history"][1]["summary"]["reused_from"],"get_event_evidence")
        self.assertEqual(s["stats"]["tool_calls"],2)
        self.assertEqual(s["generation"],"mock")
        self.cfg=AgentConfig(log_dir=self.cfg.log_dir,reuse_aggregate=False)
        check=self.workflow(OverlapMock()).run("为什么需要人工复核？",58)
        self.assertEqual(check["stats"]["executions"],2)
        self.assertEqual(check["model_evidence"]["fusion_result"],s["model_evidence"]["fusion_result"])

    def test_tampered_tool_number_after_gate(self):
        s=self.workflow(ProtocolMock()).run(QUESTION,58)
        opts=selection_options(s)
        for key,field in (("offline_prediction","mean_anomaly_probability"),("early_warning","earliest_lead_time_days")):
            copy=deepcopy(s)
            copy["model_evidence"][key][field]=100.0
            with self.assertRaises(ValidationError):
                validate_selection(copy,propose(opts),sent=opts)
