"""Phase 4B.3 真实本地事件加合成回答。未使用任何线上模型响应正文。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src.agent.config import AgentConfig
from src.agent.llm_graph import build_workflow
from src.agent.tracing import read_trace
from src.llm.answer_validator import validate_answer
from src.llm.base import decode
from src.llm.config import LLMConfig
from src.llm.context import evidence,locks,report_anchors
from src.llm.mock_client import MockClient,function,response
from src.llm.prompts import REPORT_PROMPT
from src.llm.validation import ValidationError
from src.tools import get_fusion_result


CONFLICT="离线预测正常，流式检测未发现相关告警，ConvAE 存在提前预警。不同模型覆盖的时间范围不同，需要人工复核。"
ADVICE="建议核对分析窗口与预警时序。"


class SyntheticReports(MockClient):
    """以原运行中实际观察到的工具路径为测试条件，报告文字均为独立构造。"""
    def __init__(self,*reports):
        super().__init__()
        self.reports=list(reports)
        self.requests=[]

    def complete(self,payload,timeout):
        ctx=decode(payload["messages"][1]["content"])
        if payload.get("tools"):
            if any(m["role"]=="tool" for m in payload["messages"]):
                return response(dict(action="finish"))
            return response(calls=[function(name,dict(event_id=ctx["event_id"]),f"mock_{i}") for i,name in
                                   enumerate(("get_event_evidence","get_fusion_result"),1)])
        if payload["messages"][0]["content"].endswith(REPORT_PROMPT):
            self.requests.append(ctx)
            obj=self.reports.pop(0)
            if isinstance(obj,str):
                obj=dict(facts=ctx["locked_facts"],citations=ctx["allowed_evidence_ids"],analysis=obj,advice=ADVICE)
            if callable(obj):
                obj=obj(ctx)
            return response(obj)
        return super().complete(payload,timeout)


class ReportTests(TestCase):
    @classmethod
    def setUpClass(cls):
        temp=TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.cfg=AgentConfig(log_dir=Path(temp.name))
        engine=build_workflow("llm_report",cls.cfg)
        cls.cases={i:engine.run("请分析这个事件",i) for i in (58,49,55,36)}

    def submit(self,*items,debug=False):
        self.client=SyntheticReports(*items)
        with patch("http.client.HTTPSConnection") as remote:
            w=build_workflow("llm_agent",self.cfg,LLMConfig(debug_validation=debug),self.client)
            s=w.run("为什么需要人工复核？",58)
            remote.assert_not_called()
        return s

    def check(self,analysis,*,event=58,**changes):
        s=self.cases[event]
        data=dict(facts=locks(s),citations=list(evidence(s))+["K1"] if s["knowledge_sources"] else list(evidence(s)),
                  analysis=analysis,advice=ADVICE)
        data.update(changes)
        validate_answer(s,data)

    def rejected(self,code,analysis,**kwargs):
        with self.assertRaises(ValidationError) as raised:
            self.check(analysis,**kwargs)
        self.assertEqual(raised.exception.issue["code"],code)
        return raised.exception

    def test_event_anchors_follow_local_evidence(self):
        for event,s in self.cases.items():
            anchors=report_anchors(s)
            self.check("，".join(anchors.values())+"。",event=event)
            self.assertEqual(s["model_evidence"]["fusion_result"],get_fusion_result(event)["fusion_result"])
        self.assertNotEqual(report_anchors(self.cases[58])["E3"],report_anchors(self.cases[49])["E3"])

    def test_full_dual_tool_path(self):
        s=self.submit(CONFLICT,debug=True)
        self.assertEqual([x["tool_name"] for x in s["tool_history"]],["get_event_evidence","get_fusion_result"])
        self.assertEqual(s["decision_records"][-1]["feedback_pairs"],2)
        self.assertEqual(s["generation"],"mock")
        self.assertTrue(s["validation_records"][0]["validation_passed"])
        self.assertEqual(s["usage"]["llm_calls"],4)
        self.assertEqual(s["usage"]["regenerations"],0)
        self.assertEqual(s["model_status"],"review_required")
        self.assertEqual(s["usage"]["fallbacks"],0)

    def test_window_explanation_and_negative_diagnosis(self):
        for line in ("不同模型覆盖的时间范围不同，需要人工复核。",
                     "长期预警与当前窗口判断存在差异，需要人工复核。",
                     "多源检测证据存在冲突，需要人工复核。",
                     "需要人工复核，现有证据不足以确认设备故障。"):
            self.check(line)

    def test_punctuation_and_linebreaks(self):
        self.check("离线预测“正常”；流式检测未发现相关告警。\r\nConvAE 存在提前预警——需要人工复核。")
        self.check("不同模型的观察范围（时间窗口、数据范围）不同：需要人工复核。")
        self.check("不同模型覆盖的时间范围不同……\n需要人工复核。")

    def test_inline_evidence(self):
        self.check("[E1] 离线预测正常，【E2】流式检测未发现相关告警，ConvAE 存在提前预警（E3），需要人工复核。")
        self.rejected("invalid_citation","[E9] 模型证据存在冲突，需要人工复核。")
        self.rejected("invalid_citation","[K2] 模型证据存在冲突，需要人工复核。")
        self.rejected("invalid_citation",CONFLICT,citations=["E0","E1"])

    def test_reference_must_match_branch(self):
        for text in ("[E2]离线预测正常","离线预测正常【E3】","[E1]相关告警0段","[E1]ConvAE 存在提前预警"):
            error=self.rejected("invalid_citation",text+"，需要人工复核。")
            self.assertEqual(error.issue["rule"],"wrong_branch")
        self.check("[E1]离线模型结论正常，流式检测无相关告警[E2]，需要人工复核。")

    def test_supported_metrics(self):
        self.check("离线模型平均异常概率为19.38%，流式相关告警0段，ConvAE 最早提前8.1736天，累计预警6小时，需要人工复核。")
        self.check("流式检测发现9段相关告警。",event=55)

    def test_reject_number_in_wrong_context(self):
        for text in ("平均异常概率为29.38%，需要人工复核。","累计预警8.1736小时，需要人工复核。",
                     "设备故障概率为19.38%，需要人工复核。","相关告警9段，需要人工复核。"):
            self.rejected("unsupported_number",text)
        self.rejected("unsupported_number","最早提前8.1736天。",event=49)
        for text in ("不是平均异常概率为19.38%","没有相关告警0段","相关告警0段以上",
                     "流式检测最早提前8.1736天","融合平均异常概率为19.38%"):
            self.rejected("unsupported_number",text+"，需要人工复核。")

    def test_contradictory_branch_results(self):
        for text in ("离线预测异常，需要人工复核。","流式检测发现相关告警，需要人工复核。",
                     "ConvAE 未发现提前预警，需要人工复核。","多源检测证据不存在冲突，需要人工复核。",
                     "模型间并不冲突，需要人工复核。"):
            self.rejected("unsupported_claim",text)
        self.rejected("unsupported_claim","离线预测正常。",event=55)
        self.rejected("unsupported_claim","ConvAE 存在提前预警。",event=49)
        self.rejected("unsupported_claim","流式检测未发现相关告警。",event=36)

    def test_unverified_failure_and_root_cause(self):
        for line in ("故障原因是齿轮箱损坏，需要人工复核。","测点异常确认设备故障，需要人工复核。",
                     "采样间断证明机组停机，需要人工复核。","并非不能确认设备故障，需要人工复核。",
                     "不是不能确认设备故障，需要人工复核。","预警源于齿轮箱卡滞，需要人工复核。"):
            self.rejected("unsupported_fault_diagnosis",line)
        s=self.submit("设备已发生故障，需要人工复核。",CONFLICT)
        self.assertEqual(s["answer_errors"],["unsupported_fault_diagnosis"])

    def test_fusion_guard(self):
        self.rejected("fusion_conflict",CONFLICT,facts=dict(locks(self.cases[58]),fusion="normal"))
        self.rejected("fusion_conflict","不同模型的时间范围不同。")
        self.rejected("fusion_conflict","现有证据无需人工复核。")
        self.rejected("fusion_conflict","最终融合结论为正常，需要人工复核。")
        for text in ("人工复核没有必要","人工复核不再必要","并非需要人工复核"):
            self.rejected("fusion_conflict","各项检测的覆盖范围不同，"+text+"。")

    def test_negative_and_missing_warning(self):
        self.rejected("unsupported_claim","ConvAE 未提示预警，需要人工复核。")
        for line in ("ConvAE提前预警。","ConvAE已预警。","检测结果显示预警。"):
            self.rejected("unsupported_claim",line,event=49)
        sample=dict(self.cases[58],model_evidence={"early_warning":{"evidence_available":False}})
        self.assertNotIn("E3",report_anchors(sample))

    def test_text_length(self):
        for raw,rule in [("","empty"),(" \n\t","empty"),("需复核","too_short"),("测"*161,"too_long")]:
            error=self.rejected("invalid_text_format",raw)
            self.assertEqual(error.issue["subrule"],rule)

    def test_specific_character_rules(self):
        for char,rule in [("\x00","control"),("\u200b","invisible"),("💡","unsupported_symbol"),("#","unsupported_symbol")]:
            text="[E1] 离线预测正常，"+char+"需要人工复核。"
            error=self.rejected("invalid_text_format",text)
            self.assertEqual(error.issue["subrule"],rule)
            self.assertEqual(error.position,text.index(char))

    def test_debug_precise_location(self):
        bad="[E1]　离线预测正常，\n💡需要人工复核。"
        s=self.submit(bad,CONFLICT,debug=True)
        view=s["validation_debug"][0]
        self.assertEqual(view["analysis_length"],len(bad))
        self.assertEqual(view["validation_stage"],"text")
        self.assertEqual(view["failed_rule"],"text_format")
        self.assertEqual(view["failed_subrule"],"unsupported_symbol")
        self.assertEqual(view["matched_pattern_id"],"text.unsupported_symbol")
        self.assertEqual(view["rejected_character_type"],"So")
        self.assertEqual(view["rejected_position"],bad.index("💡"))
        self.assertIn("U+1F4A1",view["rejected_fragment"])
        self.assertIn("离线",view["answer"]["analysis"])
        self.assertEqual(view["allowed_evidence_ids"],[f"E{i}" for i in range(6)])
        trace=read_trace(self.cfg.log_dir,s["run_id"])
        self.assertEqual([r["validation"] for r in trace if r.get("validation")],s["validation_records"])
        self.assertNotIn("💡",json.dumps(trace,ensure_ascii=False))

    def test_default_no_debug_and_precise_feedback(self):
        s=self.submit("检测结果含有零宽\u200b字符，需要人工复核。",CONFLICT)
        self.assertNotIn("validation_debug",s)
        self.assertFalse(any("diagnostics" in v for v in s["validation_records"]))
        issue=self.client.requests[1]["validation_errors"][0]
        self.assertEqual(issue["code"],"invalid_text_format")
        self.assertIn("零宽",issue["correction"])
        self.assertNotIn("advice",issue["correction"])

    def test_internal_identifier_localized_without_echo(self):
        line="原融合判断为 review_required，需要人工复核。"
        s=self.submit(line,CONFLICT,debug=True)
        info=s["validation_records"][0]["diagnostics"]
        self.assertEqual(info["failed_subrule"],"underscore")
        self.assertEqual(info["rejected_position"],line.index("_"))
        self.assertIn("U+005F",info["rejected_fragment"])
        self.assertNotIn("review_required",json.dumps(info))
        self.assertIn("下划线",self.client.requests[1]["validation_errors"][0]["correction"])

    def test_repair_only_text_preserves_verified_data(self):
        patch_only={"analysis":CONFLICT,"advice":ADVICE}
        s=self.submit("需复核",patch_only)
        request=self.client.requests[1]
        self.assertTrue(request["text_repair_only"])
        self.assertEqual(request["verified_citations"],list(evidence(s)))
        self.assertEqual(request["locked_facts"],locks(s))
        self.assertEqual([r["llm_call_index"] for r in s["validation_records"]],[4,5])
        self.assertEqual(s["generation"],"mock")
        self.assertEqual((s["usage"]["regenerations"],s["usage"]["fallbacks"]),(1,0))

    def test_empty_analysis_only_needs_text_repair(self):
        s=self.submit("",{"analysis":CONFLICT,"advice":ADVICE},debug=True)
        self.assertTrue(self.client.requests[1]["text_repair_only"])
        self.assertEqual(s["validation_debug"][0]["failed_subrule"],"empty")
        self.assertEqual(s["generation"],"mock")

    def test_wrong_metric_feedback_no_numeric_echo(self):
        s=self.submit("最早提前99.1234天，需要人工复核。",CONFLICT,debug=True)
        request=self.client.requests[1]
        self.assertEqual(request["validation_errors"][0]["subrule"],"earliest_lead_time_days")
        self.assertNotIn("99.1234",json.dumps(request))
        self.assertEqual(s["validation_debug"][0]["rejected_fragment"],"[数值]")
        self.assertEqual(s["generation"],"mock")

    def test_second_report_fully_checked(self):
        def changed(ctx):
            return dict(facts=dict(ctx["locked_facts"],fusion="normal"),citations=ctx["allowed_evidence_ids"],
                        analysis=CONFLICT,advice=ADVICE)
        s=self.submit("需复核",changed)
        self.assertEqual(s["answer_errors"],["invalid_text_format","fusion_conflict"])
        self.assertEqual(s["fallback_reasons"],["invalid_answer"])
        self.assertEqual(s["model_status"],"review_required")
        self.assertEqual(s["generation"],"rule")

    def test_first_attempt_cannot_omit_facts(self):
        s=self.submit({"analysis":CONFLICT,"advice":ADVICE},CONFLICT)
        self.assertEqual(s["answer_errors"],["missing_required_field"])
        self.assertNotIn("text_repair_only",self.client.requests[1])

    def test_bad_citation_feedback(self):
        def wrong(ctx):
            return dict(facts=ctx["locked_facts"],citations=["E99"],analysis=CONFLICT,advice=ADVICE)
        s=self.submit(wrong,CONFLICT)
        issue=self.client.requests[1]["validation_errors"][0]
        self.assertEqual(issue["allowed_evidence_ids"],list(evidence(s)))
        self.assertNotIn("text_repair_only",self.client.requests[1])
        self.assertNotIn("E99",json.dumps(self.client.requests[1]))

    def test_double_text_failure_fallback(self):
        s=self.submit("检测证据💡需要人工复核。","检测证据💡需要人工复核。",debug=True)
        self.assertEqual(s["generation"],"rule")
        self.assertEqual(s["usage"]["regenerations"],1)
        self.assertEqual(s["usage"]["fallbacks"],1)
        self.assertEqual(s["validation_records"][-1]["fallback_reason"],"invalid_answer")
        self.assertTrue(s["requires_human_review"])
        self.assertNotIn("💡",s["final_answer"])

    def test_private_context_excluded_from_diagnostics(self):
        s=self.submit("Authorization: Bearer fixture-private 监测行 12345678。",CONFLICT,debug=True)
        raw=json.dumps([s,self.client.requests[1]],ensure_ascii=False)
        for marker in ("fixture-private","Authorization","12345678"):
            self.assertNotIn(marker,raw)
        self.assertEqual(s["validation_debug"][0]["answer"]["analysis"],"[已隐藏]")
