"""Phase 4B.4.1 离线回放。两段 analysis 由用户提供，其他报告字段由本地证据及测试夹具补齐。"""
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src.knowledge.knowledge_repository import KnowledgeRepository
from src.llm.answer_validator import validate_answer
from src.llm.context import evidence, knowledge_text, locks
from src.llm.validation import ValidationError
from src.agent.config import AgentConfig
from src.agent.llm_graph import build_workflow
from src.llm.base import decode
from src.llm.config import LLMConfig
from src.llm.context import knowledge
from src.llm.knowledge_claims import knowledge_anchors
from src.llm.mock_client import MockClient, function, response
from src.llm.prompts import REPORT_PROMPT
from src.retrieval.evidence_gate import check_knowledge, with_model
from src.tools import get_event_evidence

# fc7567f92c26452b909b2c011759feb3 的两个原始分析字段。不要归一化这里的空格与标点。
ANALYSES=(
    "离线预测正常、流式检测未发现相关告警,但 ConvAE 存在提前预警,多源检测证据存在冲突,需要人工复核。重构误差只是异常线索,不能确认设备故障。",
    "离线预测正常,流式检测未发现相关告警,但 ConvAE 存在提前预警,多源检测证据存在冲突,需要人工复核。重构误差仅作异常线索,不能确认设备故障。",
)
MAPPING=("ae.alert#0001","ae.error#0001","stats.spread#0001","scada.shift#0001","care.window#0001")
VERIFIED=[f"E{i}" for i in range(6)]+[f"K{i}" for i in range(1,5)]
ADVICE="建议核对分析窗口与预警时序。"
# 真实日志只保存了检索词摘要。用独立测试问题对日志记录的五条可见资料再跑 Gate。
QUESTION="结合知识库解释模型预警、重构误差、标准差、结构性变化和十分钟记录的局限，为什么需要复核？"


def replay_state(event=58, mapping=MAPPING):
    model=get_event_evidence(event)
    cards={c.chunk_id:c.as_card() for c in KnowledgeRepository().chunks}
    hits=[cards[cid] for cid in mapping]
    gate=check_knowledge(QUESTION,hits,"domain_knowledge",set(cards),event=model)
    assert gate["accepted_evidence"]==list(mapping),gate
    state=with_model(gate,model,[],QUESTION)
    return dict(state,run_id="offline-replay",event_id=model["event_id"],asset_id=model["asset_id"],
                farm_id=model["farm_id"],model_evidence=model,sensor_evidence=model["sensor_evidence"],
                time_gaps=[],sensor=None,knowledge_evidence=hits,knowledge_sources=hits,
                retrieval=[dict(accepted=list(mapping),rejected=[])],evidence_status=state["status"])


def report(s,analysis,refs=None):
    return dict(analysis=analysis,advice=ADVICE,facts=locks(s),
                citations=refs if refs is not None else list(evidence(s))+list(knowledge_text(s)))


class GroundingTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s=replay_state()

    def test_real_analyses(self):
        for index,text in enumerate(ANALYSES,4):
            with self.subTest(call=index):
                self.assertEqual((len(text),text[59:61]),(73,"异常"))
                validate_answer(self.s,report(self.s,text,VERIFIED))

    def accepts(self,text,*,state=None,refs=None):
        s=state or self.s
        validate_answer(s,report(s,text,refs))

    def rejects(self,text,*,state=None,refs=None,code=None,rule=None):
        with self.assertRaises(ValidationError) as exc:
            self.accepts(text,state=state,refs=refs)
        err=exc.exception
        if code:
            self.assertEqual(err.issue["code"],code)
        if rule:
            self.assertEqual(err.issue["subrule"],rule)
        return err

    def test_supported_claims_in_full_reports(self):
        for text in ("重构误差可以作为异常线索。","重构误差仅作异常线索，不能确认设备故障。",
                     "模型预警不能单独确认真实故障。","当前证据不足以确定设备故障根因。",
                     "离线预测正常，但 ConvAE 存在提前预警。"):
            with self.subTest(text=text):
                self.accepts(text+"需要人工复核。")
        self.accepts("多源检测证据存在冲突，需要人工复核。")

    def test_evidence_does_not_replace_review(self):
        self.rejects("重构误差只是异常线索。",code="fusion_conflict",rule="missing_human_review")

    def test_different_event_without_conflict(self):
        state=replay_state(49)
        self.accepts("重构误差可以作为异常线索。",state=state)
        self.accepts("模型预警不能单独确认真实故障。",state=state)
        self.rejects(ANALYSES[0],state=state,rule="warning_status")
        self.rejects(ANALYSES[0],state=dict(self.s,event_id="49"),rule="event_scope")

    def test_all_unsafe_assertions(self):
        for text in ("已确认设备发生故障。","已确定风机发生电压异常。","已确认传感器损坏。",
                     "ConvAE 已经证明设备故障。","已确定故障根因是电网电压不平衡。",
                     "可以取消人工复核。","已确认设备故障，但还需要进一步检查。",
                     "虽然不能排除误报，但已经确定设备损坏。"):
            with self.subTest(text=text):
                # 加上复核要求，防止仅因缺失复核字样而通过负向测试。
                error=self.rejects(text+"需要人工复核。")
                self.assertNotEqual(error.issue["rule"],"missing_human_review")

    def test_tail_diagnosis_cannot_hide_in_good_analysis(self):
        for tail in ("但本机组已发生故障。","电压波动已证实传感器损坏。","所以可以确认机组停机。",
                     "并非不能确认设备故障。","当前证据不足以确定设备故障根因是电网电压不平衡。"):
            err=self.rejects(ANALYSES[1]+tail,code="unsupported_fault_diagnosis")
            self.assertGreaterEqual(err.position,len(ANALYSES[1]))

    def test_reject_cause_and_event_inference(self):
        for tail in ("预警由电压波动引起。","原因在于测点漂移。","电网波动导致温度变化。"):
            self.rejects(ANALYSES[0]+tail,rule="unsupported_causality")
        for tail in ("本次风机存在电压异常。","已确定机组电压不平衡。","电压已经异常。"):
            self.rejects(ANALYSES[1]+tail,code="unsupported_claim")

    def test_invalid_numbers_cannot_hide_in_knowledge(self):
        self.rejects(ANALYSES[0]+"异常概率为88%。",code="unsupported_number")

    def test_general_knowledge_does_not_prove_equipment_state(self):
        for claim in ("本机存在电网电压不平衡。","传感器出现漂移。","机组已经发生过载。"):
            self.rejects(ANALYSES[0]+claim,rule="equipment_inference")
        self.accepts("重构误差仅是异常提示，不能据此判定设备损坏，需要人工复核。")

    def test_knowledge_cannot_change_fusion_or_branch(self):
        self.rejects(ANALYSES[0]+"融合判断为正常。",code="fusion_conflict")
        self.rejects(ANALYSES[1]+"流式检测发现相关告警。",rule="stream_status")

    def test_variants_and_inline_identifiers(self):
        for claim in ("【K2】重构误差可被视为异常线索；不能确认设备故障。","重构残差只能作为异常提示[K2].",
                      "自编码器的重构误差可用作潜在异常的线索。","观测值与重构值之间的偏差可视作异常线索。",
                      "模型预警不等于已确认的故障（K1）。","模型预警与已确认的故障是两类证据。"):
            with self.subTest(claim=claim):
                self.accepts("需要人工复核。"+claim,refs=VERIFIED)

    def test_wrong_reference_in_prose(self):
        for claim in ("[K1]重构误差仅作异常线索。","重构误差可用作异常线索【K3】。",
                      "重构误差仅作异常线索。[K1]","[E5]重构误差可作为异常线索。"):
            self.rejects("需要人工复核。"+claim,refs=VERIFIED,code="invalid_citation",
                         rule="knowledge_reference_mismatch")

    def test_cited_only_irrelevant_knowledge(self):
        error=self.rejects(ANALYSES[0],refs=list(evidence(self.s))+["K3"],rule="knowledge_not_cited")
        self.assertEqual(error.issue["supporting_evidence_ids"],["K2"])
        self.assertIsNone(error.verified_citations)

    def test_no_retrieval_no_permission(self):
        s=dict(self.s,knowledge_sources=[],knowledge_evidence=[],retrieval=[])
        self.rejects(ANALYSES[0],state=s,rule="knowledge_unsupported")
        self.rejects(ANALYSES[0],state=s,refs=VERIFIED,code="invalid_citation")
        self.accepts("离线预测正常，但 ConvAE 存在提前预警，需要人工复核。",state=s)

    def test_missing_or_unreviewed_document(self):
        self.rejects(ANALYSES[0],refs=VERIFIED+["K99"],code="invalid_citation")
        missing=dict(self.s,knowledge_sources=self.s["knowledge_sources"][:1])
        self.rejects(ANALYSES[0],state=missing,refs=VERIFIED,code="invalid_citation")
        stale=dict(self.s,retrieval=[])
        self.assertEqual(knowledge_anchors(stale),{})
        self.rejects("需要人工复核，核对测量数据。",state=stale,refs=VERIFIED,code="invalid_citation")

    def test_rejection_wins_over_another_acceptance(self):
        s=dict(self.s,retrieval=self.s["retrieval"]+[dict(accepted=[],rejected=[MAPPING[1]])])
        self.assertNotIn(MAPPING[1],[h["chunk_id"] for h in knowledge(s).values()])
        self.rejects(ANALYSES[1],state=s,rule="knowledge_unsupported")

    def test_same_number_unrelated_or_negated_content(self):
        for content in ("重构误差与误报有关。异常线索需核查。","重构误差不能用作异常线索。",
                        "标准差可以作为异常线索。","无关。"*110+"重构误差可用作异常线索。"):
            hits=list(self.s["knowledge_evidence"])
            hits[1]=dict(hits[1],content=content)
            altered=dict(self.s,knowledge_evidence=hits)
            self.assertNotIn("K2",knowledge_anchors(altered))
            self.rejects(ANALYSES[0],state=altered,rule="knowledge_unsupported")

    def test_id_and_order_do_not_define_meaning(self):
        s=replay_state(mapping=MAPPING[::-1])
        self.assertIn("K4",knowledge_anchors(s))
        self.accepts("需要人工复核。重构误差只是异常线索[K4]。",state=s)
        self.rejects("需要人工复核。重构误差只是异常线索[K2]。",state=s,code="invalid_citation")
        hits=[dict(self.s["knowledge_evidence"][1],doc_id="synthetic",chunk_id="synthetic#0008")]
        swapped=dict(self.s,knowledge_evidence=hits,knowledge_sources=hits,
                     retrieval=[dict(accepted=["synthetic#0008"],rejected=[])])
        self.accepts("需要人工复核。[K1]重构误差可以作为异常线索。",state=swapped)

    def test_no_cross_turn_authority(self):
        for fields in [dict(run_id="previous"),dict(event_id="36")]:
            previous=dict(self.s,retrieval=[dict(self.s["retrieval"][0],**fields)])
            self.assertEqual(knowledge_text(previous),{})
            self.rejects(ANALYSES[0],state=previous,refs=VERIFIED)
        state=replay_state(mapping=(MAPPING[2],MAPPING[3]))
        self.rejects(ANALYSES[1],state=state,rule="knowledge_unsupported")

    def test_wrong_sensor_and_asset_are_filtered(self):
        for change in [dict(sensor_id="sensor_139"),dict(asset_id="999"),dict(event_id="49")]:
            bad=dict(self.s["knowledge_evidence"][1],**change)
            state=dict(self.s,sensor="sensor_140_std",knowledge_evidence=[bad],knowledge_sources=[bad])
            self.assertEqual(knowledge_text(state),{})
            self.rejects(ANALYSES[0],state=state,rule="knowledge_unsupported")
        bad=dict(self.s["sensor_evidence"],description=dict(base_signal="sensor_139"))
        self.rejects(ANALYSES[0],state=dict(self.s,sensor="sensor_140_std",sensor_evidence=bad),rule="sensor_scope")


AGENT_QUESTION="结合知识库，为什么重构误差只能作为异常线索，不能直接确认设备故障？"


class ReportFixture(MockClient):
    """计划走原 Mock，取证使用两个真实工具。只替换报告生成和同批工具选择。"""
    def __init__(self,*analyses):
        super().__init__()
        self.inputs=[]
        self.analyses=list(analyses)

    def complete(self,payload,timeout):
        messages=payload["messages"]
        ctx=decode(messages[1]["content"])
        if payload.get("tools"):
            if any(m["role"]=="tool" for m in messages):
                return response({"action":"finish"})
            return response(calls=[
                function("get_event_evidence",dict(event_id=ctx["event_id"]),"evidence"),
                function("search_knowledge_base",dict(query="自编码器 重构误差 异常线索 模型预警",
                                                      mode="bm25",top_k=8),"knowledge")])
        if messages[0]["content"].endswith(REPORT_PROMPT):
            self.inputs.append(ctx)
            analysis=self.analyses.pop(0)
            if callable(analysis):
                return response(analysis(ctx))
            data=dict(analysis=analysis,advice=ADVICE)
            if not ctx.get("text_repair_only"):
                data.update(facts=ctx["locked_facts"],citations=ctx["allowed_evidence_ids"])
            return response(data)
        return super().complete(payload,timeout)


class JointAgentTests(TestCase):
    @classmethod
    def setUpClass(cls):
        temp=TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.cfg=AgentConfig(log_dir=Path(temp.name))
        cls.options=LLMConfig(debug_validation=True)

    def execute(self,client,query=AGENT_QUESTION,event=58):
        with patch("http.client.HTTPSConnection") as remote:
            s=build_workflow("llm_agent",self.cfg,self.options,client).run(query,event)
            remote.assert_not_called()
        self.assertLessEqual(s["usage"]["llm_calls"],5)
        self.assertEqual(self.options.max_llm_calls,5)
        if event and "fusion_result" in s["model_evidence"]:
            self.assertEqual(s["model_evidence"]["fusion_result"],get_event_evidence(event)["fusion_result"])
        return s

    def test_joint_reports_with_real_tools(self):
        for analysis in ANALYSES:
            client=ReportFixture(analysis)
            s=self.execute(client)
            self.assertEqual(s["generation"],"mock")
            self.assertTrue(s["validation_records"][0]["validation_passed"])
            self.assertEqual(s["model_status"],"review_required")
            self.assertTrue(s["model_conflict"] and s["requires_human_review"])
            self.assertEqual(s["usage"]["llm_calls"],4)
            self.assertEqual(s["usage"]["rag_calls"],1)
            self.assertIn(analysis,s["final_answer"])
            self.assertIn("重构误差可用作异常线索",str(client.inputs[0]["knowledge_anchors"]))

    def test_uncited_relation_requests_new_citations(self):
        def omit(ctx):
            relevant={k for k,v in ctx["knowledge_anchors"].items() if any("重构" in phrase for phrase in v)}
            return dict(facts=ctx["locked_facts"],analysis=ANALYSES[0],advice=ADVICE,
                        citations=[k for k in ctx["allowed_evidence_ids"] if k not in relevant])
        client=ReportFixture(omit,ANALYSES[1])
        s=self.execute(client)
        self.assertEqual(s["generation"],"mock")
        self.assertEqual(s["usage"]["regenerations"],1)
        self.assertEqual(s["usage"]["fallbacks"],0)
        ctx=client.inputs[1]
        self.assertNotIn("text_repair_only",ctx)
        issue=ctx["validation_errors"][0]
        self.assertEqual(issue["subrule"],"knowledge_not_cited")
        self.assertEqual(issue["relation"],"reconstruction_clue")
        for key in issue["supporting_evidence_ids"]:
            self.assertIn(key,ctx["knowledge_anchors"])
        self.assertTrue(issue["supporting_evidence_ids"])
        self.assertNotIn(ANALYSES[0],str(ctx))

    def test_supported_scope_is_preserved_on_text_repair(self):
        def diagnosis(ctx):
            refs=[k for k in ctx["allowed_evidence_ids"] if k.startswith("E") or
                  any("重构" in p for p in ctx["knowledge_anchors"].get(k,()))]
            return dict(facts=ctx["locked_facts"],analysis=ANALYSES[0]+"机组已经损坏。",advice=ADVICE,citations=refs)
        client=ReportFixture(diagnosis,ANALYSES[1])
        s=self.execute(client)
        self.assertEqual(s["answer_errors"],["unsupported_fault_diagnosis"])
        self.assertEqual(s["generation"],"mock")
        ctx=client.inputs[1]
        self.assertTrue(ctx["text_repair_only"])
        self.assertTrue(set(ctx["knowledge_anchors"])<=set(ctx["verified_citations"]))
        self.assertTrue(set(ctx["retrieved_knowledge"])<=set(ctx["verified_citations"]))
        self.assertNotIn("机组已经损坏",str(ctx))
        self.assertNotIn("机组已经损坏",str(s["trace"]))
        self.assertIn("knowledge_evidence_ids",ctx["validation_errors"][0])

    def test_double_failure_falls_back(self):
        s=self.execute(ReportFixture(ANALYSES[0]+"由于测点漂移。",ANALYSES[1]+"可以取消人工复核。"))
        self.assertEqual(s["generation"],"rule")
        self.assertEqual(s["fallback_reasons"],["invalid_answer"])
        self.assertEqual(s["answer_errors"],["unsupported_claim","fusion_conflict"])
        self.assertTrue(s["requires_human_review"])
        self.assertEqual((s["usage"]["regenerations"],s["usage"]["fallbacks"]),(1,1))
        self.assertNotIn("可以取消人工复核",s["final_answer"])

    def test_existing_mock_no_rag(self):
        s=self.execute(MockClient(),"只看离线检测结果")
        self.assertEqual((s["generation"],s["usage"]["rag_calls"]),("mock",0))
        self.assertEqual(knowledge_anchors(s),{})

    def test_knowledge_only_and_reused_session(self):
        w=build_workflow("llm_agent",self.cfg,self.options,MockClient())
        with patch("http.client.HTTPSConnection") as remote:
            a=w.run("重构误差可以作为异常线索吗？",session_id="knowledge-turns")
            b=w.run("什么是电压不平衡？",session_id="knowledge-turns")
            remote.assert_not_called()
        self.assertTrue(knowledge_anchors(a))
        validate_answer(a,report(a,"重构误差可以作为异常线索。"))
        self.assertNotIn(MAPPING[1],[h["chunk_id"] for h in knowledge(b).values()])
        with self.assertRaises(ValidationError):
            validate_answer(b,report(b,"重构误差可以作为异常线索。"))

    def test_event_36_gap_cannot_prove_shutdown(self):
        s=self.execute(MockClient(),"数据间断能证明停机吗？",36)
        self.assertTrue(s["gap_risk"] and s["requires_human_review"])
        self.assertIn("不能证明停机",s["final_answer"])
        validate_answer(s,report(s,"采样间断不能证明机组停机。"))
        with self.assertRaises(ValidationError) as exc:
            validate_answer(s,report(s,"数据间断证明机组已经停机。"))
        self.assertEqual(exc.exception.issue["code"],"unsupported_fault_diagnosis")
