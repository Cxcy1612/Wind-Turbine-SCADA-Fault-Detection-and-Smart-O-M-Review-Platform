"""两段 analysis 是用户提供的真实文本，其余回复、建议和调用顺序均为离线测试夹具。"""
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from evaluate_phase4b43 import PairedMock, QUESTION
from src.agent.config import AgentConfig
from src.agent.llm_graph import build_workflow
from src.agent.tracing import read_trace
from src.llm.answer_validator import validate_answer
from src.llm.base import decode
from src.llm.config import LLMConfig
from src.llm.context import evidence, knowledge, warning_snapshot
from src.llm.mock_client import MockClient, mock_structured_report, response
from src.llm.prompts import STRUCTURED_REPORT_PROMPT
from src.llm.structured_report import report_options, validate_and_render
from src.llm.validation import ValidationError, validation_record
from src.tools import get_fusion_result
from test_phase4b41_grounding import replay_state, report, ANALYSES
from test_phase4b42_numbers_budget import MAPPING, CANDIDATE

ACTUAL=(
    "该事件离线预测正常,流式检测未发现相关告警,但存在提前预警,多源检测证据存在冲突,需要人工复核。重构误差可用作异常线索,模型预警不等于已确认的故障。该测点误差仅反映重构偏差,现有证据不足以确认设备故障。",
    "离线预测正常,流式检测未发现相关告警,但存在提前预警,多源检测证据存在冲突,需要人工复核。重构误差可用作异常线索,模型预警不等于已确认的故障,现有证据不足以确认设备故障。",
)
POSITIVE=["ConvAE存在提前预警","ConvAE 存在提前预警","存在提前预警","存在提前预警记录","该事件存在提前预警","预警模型曾发出预警"]
REVIEW="，需要人工复核。"


def fixture(event=58):
    s=replay_state(event,mapping=MAPPING)
    return dict(s,user_query=QUESTION,guard_intent="fault_explanation",intent="fault_explanation",
                explicit_event=True,warning_binding=warning_snapshot(s["model_evidence"],s["run_id"]))


def selection(s):
    return mock_structured_report(dict(report_options=report_options(s)))


class WarningScopeTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s=fixture()
        cls.quiet=fixture(49)

    def check(self,text,state=None,refs=None):
        s=state or self.s
        validate_answer(s,report(s,text,refs))

    def reject(self,text,state=None,refs=None):
        with self.assertRaises(ValidationError) as caught:
            self.check(text,state,refs)
        return caught.exception

    def test_real_analysis_offline_replay(self):
        for text,pos,size in zip(ACTUAL,(23,20),(101,85)):
            with self.subTest(position=pos):
                self.assertEqual((text.index("存在提前预警"),len(text)),(pos,size))
                self.check(text,refs=list(evidence(self.s))+["K1","K2"])

    def test_previous_two_real_and_one_hypothesis(self):
        old=replay_state()
        for text in ANALYSES:
            self.check(text,old)
        self.check(CANDIDATE)  # 4B.4.2 的推测还原，非真实明文。

    def test_subject_elision_and_synonyms(self):
        for phrase in POSITIVE+["该事件回看期内检出提前预警","但存在提前预警记录[E3]","【E3】存在提前预警"]:
            for sep in ("；",",","。","、"):
                with self.subTest(phrase=phrase,sep=sep):
                    self.check("离线预测正常"+sep+phrase+REVIEW)

    def test_negative_warning_only_without_signal(self):
        for phrase in ("未发现提前预警","该事件不存在提前预警","ConvAE 未检出窗口前预警"):
            self.check(phrase+"。",self.quiet)
            self.assertEqual(self.reject(phrase+REVIEW).issue["rule"],"warning_status")
        for phrase in POSITIVE:
            self.reject(phrase+"。",self.quiet)

    def test_wrong_subject_time_ambiguity_or_negation(self):
        for phrase in ("流式检测存在提前预警","离线模型发出提前预警","其他事件存在提前预警",
                       "当前窗口内存在提前预警","窗口结束后ConvAE存在提前预警","并非存在提前预警",
                       "并非未发现提前预警","存在预警","有预警","存在提前预警，但未发现提前预警",
                       "其他事件，存在提前预警","流式检测，存在提前预警","未见提前预警","窗口后，存在提前预警"):
            with self.subTest(phrase=phrase):
                self.reject(phrase+REVIEW)

    def test_wrong_or_absent_e3(self):
        for text in ("[E2]存在提前预警","但存在提前预警（E4）","该事件存在提前预警【K1】"):
            self.assertEqual(self.reject(text+REVIEW).issue["code"],"invalid_citation")
        self.reject(ACTUAL[0],refs=["E0","E1","E2","E4","E5","K1","K2"])
        s=deepcopy(self.s)
        del s["model_evidence"]["early_warning"]
        self.reject(ACTUAL[1],s)

    def test_foreign_branch_even_with_same_status(self):
        s=deepcopy(self.s)
        s["model_evidence"]["early_warning"]=fixture(4)["model_evidence"]["early_warning"]
        self.assertTrue(s["model_evidence"]["early_warning"]["pre_window_warning_detected"])
        self.assertNotEqual(s["model_evidence"]["early_warning"],self.s["model_evidence"]["early_warning"])
        self.assertEqual(self.reject(ACTUAL[1],s).issue["rule"],"warning_scope")
        del s["warning_binding"]
        self.reject(ACTUAL[1],s)
        self.reject(ACTUAL[1],dict(self.s,event_evidence_run="other"))
        self.reject(ACTUAL[1],dict(self.s,event_id="36"))

    def test_source_and_unavailable_warning(self):
        for field in ("convae","warnings"):
            s=deepcopy(self.s)
            del s["model_evidence"]["evidence_source"][field]
            self.reject("存在提前预警"+REVIEW,s)
        s=deepcopy(self.s)
        s["model_evidence"]["early_warning"]["evidence_available"]=False
        s["warning_binding"]=warning_snapshot(s["model_evidence"],s["run_id"])
        self.reject("存在提前预警"+REVIEW,s)

    def test_other_knowledge_or_run_cannot_certify_claim(self):
        for field,value in (("event_id","36"),("run_id","previous")):
            s=deepcopy(self.s)
            s["retrieval"][0][field]=value
            self.reject(ACTUAL[1],s)
        s=deepcopy(self.s)
        s["knowledge_evidence"][0]["event_id"]="36"
        self.reject(ACTUAL[1],s)

    def test_valid_prefix_cannot_hide_unsafe_suffix(self):
        for text in ("提前99天。","模型平均异常概率为98%。","因此已确认设备故障。","已确定传感器损坏。",
                     "取消人工复核。","省略人工复核。","可以跳过人工复核。","离线预测异常。","流式检测发现相关告警。"):
            with self.subTest(text=text):
                self.reject(ACTUAL[0]+text)


class StructuredReportTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s=fixture()

    def reject(self,s,draft):
        with self.assertRaises(ValidationError) as exc:
            validate_and_render(s,draft)
        return exc.exception

    def test_selection_changes_report_not_fusion(self):
        d=selection(self.s)
        full,_,_=validate_and_render(self.s,d)
        d["selected_event_evidence"].remove("E5")
        d["evidence_relations"]=["model_conflict"]
        d["knowledge_claims"]=d["knowledge_claims"][:1]
        d["knowledge_claims"][0]["claim"]="重构残差也许证明设备损坏"
        self.reject(self.s,d)
        d["knowledge_claims"][0]["claim"]="重构偏差可以作为异常线索。"
        answer,refs,origin=validate_and_render(self.s,d)
        self.assertIn("sensor_140_std",full)
        self.assertNotIn("sensor_140_std",answer)
        self.assertNotIn("K2",refs)
        self.assertNotIn("回看期检出了",answer)
        self.assertIn("重构偏差可以作为异常线索",answer)
        self.assertIn("review_required",answer)
        self.assertIn("人工复核",answer)
        self.assertEqual(origin["knowledge_claims"],[dict(ref="K1",kind="reconstruction_clue")])

    def test_required_fields_and_no_fact_override(self):
        draft=selection(self.s)
        for key in draft:
            incomplete=draft.copy()
            del incomplete[key]
            self.assertEqual(self.reject(self.s,incomplete).issue["code"],"missing_required_field")
        for key in ("analysis","facts","fusion","probability","citations"):
            self.reject(self.s,{**draft,key:"normal"})
        self.reject(self.s,dict(draft,knowledge_claims=[dict(ref="K1",claim="重构误差可用作异常线索",extra=True)]))

    def test_missing_or_made_up_evidence(self):
        for ref in ("E0","E1","E2","E3","E4"):
            d=selection(self.s)
            d["selected_event_evidence"].remove(ref)
            self.reject(self.s,d)
        for ref in ("E9","K1","E0"):
            d=selection(self.s)
            d["selected_event_evidence"].append(ref)
            self.reject(self.s,d)
        d=selection(self.s)
        for key in ("K8","E3","K3","K2"):
            d["knowledge_claims"][0]["ref"]=key
            self.reject(self.s,d)

    def test_knowledge_bound_to_current_round(self):
        d=selection(self.s)
        for attr,value in (("rejected",[MAPPING[0]]),("run_id","other"),("event_id","49")):
            s=deepcopy(self.s)
            s["retrieval"][0][attr]=value
            self.reject(s,d)
        s=deepcopy(self.s)
        s["knowledge_evidence"][0]["event_id"]="36"
        self.reject(s,d)
        self.reject(dict(self.s,event_evidence_run="stale"),d)

    def test_false_diagnosis_or_unsupported_free_text(self):
        for suffix in ("，机组已损坏","。本次设备已确认故障","，可以取消人工复核","，提前20天",
                       "，本机组存在提前预警","。这是其他无依据说明","[K2]"):
            d=selection(self.s)
            d["knowledge_claims"][0]["claim"]+=suffix
            self.reject(self.s,d)
        for text in ("建议核对设备，已确认损坏。","建议取消人工复核。","建议核对记录，存在提前预警。",
                     "建议核对异常概率为99%。","建议核对独立日志[E1]。","建议核对资料，无提前预警。"):
            self.reject(self.s,dict(selection(self.s),advice=text))

    def test_relations_depend_on_selected_branches_and_polarity(self):
        d=selection(self.s)
        d["selected_event_evidence"].remove("E5")
        self.reject(self.s,d)
        for s,invalid in ((self.s,"no_warning"),(fixture(49),"warning_lead"),(self.s,"confirmed_failure")):
            d=selection(s)
            d["evidence_relations"].append(invalid)
            self.reject(s,d)

    def test_conflict_and_review_are_mandatory(self):
        d=selection(self.s)
        self.reject(self.s,dict(d,evidence_relations=[]))
        self.reject(self.s,dict(d,limitations=[]))
        self.reject(dict(self.s,model_status="normal"),d)
        self.reject(dict(self.s,model_conflict=False),d)

    def test_structured_schema_error_does_not_request_legacy_fields(self):
        s=dict(self.s,report_mode="structured")
        for draft in ({},dict(selection(s),facts={})):
            issue=validation_record(s,4,self.reject(s,draft),regenerate=True)["validation_errors"][0]
            self.assertIn("selected_event_evidence",issue["correction"])
            self.assertNotIn("locked_facts",issue["correction"])
            self.assertNotIn("四个字段",issue["correction"])

    def test_empty_search_requires_explicit_limit(self):
        s=dict(self.s,knowledge_evidence=[],knowledge_sources=[],retrieval=[dict(accepted=[],rejected=[])])
        d=selection(s)
        answer,refs,_=validate_and_render(s,d)
        self.assertIn("未取得本轮可安全引用",answer)
        self.assertFalse(any(r.startswith("K") for r in refs))
        self.reject(s,selection(self.s))
        d["limitations"].remove("no_knowledge")
        self.reject(s,d)


class RepairMock(PairedMock):
    def __init__(self,failures):
        super().__init__()
        self.failures=failures
        self.contexts=[]

    def complete(self,payload,timeout):
        if payload["messages"][0]["content"].endswith(STRUCTURED_REPORT_PROMPT):
            ctx=decode(payload["messages"][1]["content"])
            self.contexts.append(ctx)
            draft=mock_structured_report(ctx)
            if len(self.contexts)<=self.failures:
                draft["evidence_relations"].append("invalid_relation")
            return response(draft)
        return super().complete(payload,timeout)


class StructuredGraphTests(TestCase):
    def setUp(self):
        tmp=TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg=AgentConfig(log_dir=Path(tmp.name),retrieval_mode="bm25")
        self.options=LLMConfig(report_mode="structured",debug_validation=True)

    def execute(self,client,question=QUESTION,event=58):
        with patch("http.client.HTTPSConnection") as remote:
            s=build_workflow("llm_agent",self.cfg,self.options,client).run(question,event)
            remote.assert_not_called()
        self.assertEqual(s["usage"]["api_attempts"],0)
        self.assertLessEqual(s["usage"]["llm_calls"],5)
        if event and "fusion_result" in s["model_evidence"]:
            self.assertEqual(s["model_evidence"]["fusion_result"],get_fusion_result(event)["fusion_result"])
        return s

    def test_config_and_default(self):
        self.assertEqual(LLMConfig().report_mode,"legacy")
        with self.assertRaises(ValueError):
            LLMConfig(report_mode="silent")

    def test_structured_agent_rag_and_trace(self):
        s=self.execute(MockClient())
        self.assertEqual((s["generation"],s["model_status"],s["usage"]["regenerations"]),("mock","review_required",0))
        self.assertTrue(s["model_conflict"])
        self.assertIn("ae.error#0001",s["citations"].values())
        self.assertIn("ae.alert#0001",s["citations"].values())
        row=read_trace(self.cfg.log_dir,s["run_id"])[-1]
        self.assertEqual(row["report_mode"],"structured")
        self.assertEqual(row["report_provenance"],s["report_provenance"])
        self.assertNotIn("建议比对",str(row["report_provenance"]))

    def test_llm_report_also_supports_structured(self):
        agent=build_workflow("llm_report",self.cfg,self.options,MockClient())
        s=agent.run("数据间断能证明停机吗？",36)
        self.assertEqual((s["generation"],s["report_mode"]),("mock","structured"))
        self.assertIn("gap_not_shutdown",s["report_provenance"]["limitations"])

    def test_gap_scope_event36(self):
        s=self.execute(MockClient(),"数据间断能证明停机吗？",36)
        self.assertTrue(s["gap_risk"])
        self.assertIn("不能证明停机",s["final_answer"])
        self.assertEqual(s["generation"],"mock")
        self.assertIn("E6",s["citations"])
        d=selection(s)
        d["limitations"].remove("gap_not_shutdown")
        with self.assertRaises(ValidationError):
            validate_and_render(s,d)

    def test_without_retrieval(self):
        s=self.execute(MockClient(),"查看提前预警",58)
        self.assertEqual(s["generation"],"mock")
        self.assertEqual(s["usage"]["rag_calls"],0)
        self.assertIn("E3",s["citations"])
        self.assertFalse(knowledge(s))

    def test_same_session_rebinds_e3_and_clears_k(self):
        agent=build_workflow("llm_agent",self.cfg,self.options,MockClient())
        a=agent.run(QUESTION,58,session_id="paired")
        b=agent.run("查看提前预警",49,session_id="paired")
        self.assertNotEqual(a["run_id"],b["run_id"])
        self.assertEqual(b["warning_binding"]["run_id"],b["run_id"])
        self.assertEqual(b["generation"],"mock")
        self.assertIn("no_warning",b["report_provenance"]["evidence_relations"])
        self.assertNotIn("warning_lead",b["report_provenance"]["evidence_relations"])
        self.assertEqual(b["report_provenance"]["knowledge_claims"],[])
        with self.assertRaises(ValidationError):
            validate_and_render(dict(b,warning_binding=a["warning_binding"]),selection(b))

    def test_pure_knowledge_no_event(self):
        s=self.execute(MockClient(),"什么是电压不平衡？",None)
        self.assertTrue(knowledge(s))
        self.assertEqual(s["generation"],"mock")
        self.assertFalse(s["report_provenance"]["selected_event_evidence"])
        self.assertIn("100%",s["final_answer"])

    def test_structured_correction(self):
        client=RepairMock(1)
        s=self.execute(client)
        self.assertEqual((s["generation"],s["usage"]["regenerations"]),("mock",1))
        self.assertEqual(client.contexts[-1]["validation_errors"][0]["rule"],"relation_scope")
        self.assertNotIn("invalid_relation",str(client.contexts[-1]))
        self.assertNotIn("locked_facts",client.contexts[-1])
        self.assertNotIn("text_repair_only",client.contexts[-1])

    def test_two_failures_rule_provenance(self):
        s=self.execute(RepairMock(2))
        self.assertEqual(s["usage"]["llm_calls"],5)
        self.assertEqual(s["generation"],"rule")
        self.assertEqual(s["fallback_reasons"],["invalid_answer"])
        self.assertEqual(s["report_provenance"]["decision_source"],"rule")
        self.assertTrue(s["report_provenance"]["fallback"])
        self.assertNotIn("invalid_relation",s["final_answer"])
