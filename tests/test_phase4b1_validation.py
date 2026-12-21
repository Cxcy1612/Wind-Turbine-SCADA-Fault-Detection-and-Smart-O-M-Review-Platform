"""使用真实本地知识和 Chat Completions 格式的构造响应。没有历史 DeepSeek 草稿，也不联网。"""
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
from src.llm.context import knowledge_text, locks, evidence
from src.llm.mock_client import MockClient, mock_report, response
from src.llm.schemas import structured, REPORT
from src.llm.validation import ValidationError


QUESTION="什么是电压不平衡？"
FORMULA="电压不平衡度为负序电压幅值与正序电压幅值之比乘以100%。"


def completion(**changes):
    """固定消息信封，动态复制当前本地事实。这里的文本仅为回归样例。"""
    def reply(payload):
        ctx=decode(payload["messages"][1]["content"])
        report=mock_report(ctx)
        report.update(changes)
        return dict(id="fixture",object="chat.completion",model="deepseek-flash",
                    choices=[dict(index=0,finish_reason="stop",
                                  message=dict(role="assistant",content=json.dumps(report,ensure_ascii=False)))])
    return reply


class ValidationTests(TestCase):
    @classmethod
    def setUpClass(cls):
        temp=TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.cfg=AgentConfig(log_dir=Path(temp.name))
        engine=build_workflow("llm_report",cls.cfg)
        cls.s=engine.run(QUESTION)
        cls.event=engine.run("为什么需要人工复核？",58)
        cls.text=knowledge_text(cls.s)["K1"]

    def run_script(self,*script,debug=False):
        client=MockClient(script)
        with patch("http.client.HTTPSConnection") as remote:
            s=build_workflow("llm_report",self.cfg,LLMConfig(debug_validation=debug),client).run(QUESTION)
            remote.assert_not_called()
        return s

    def report(self,s=None,**changes):
        s=self.s if s is None else s
        data=dict(facts=locks(s),citations=list(evidence(s))+list(knowledge_text(s)),
                  analysis="电压不平衡度反映各相电压的不对称程度。",advice="建议核对三相电压的同步测量记录。")
        data.update(changes)
        return data

    def reject(self,code,field,s=None,**changes):
        s=self.s if s is None else s
        with self.assertRaises(ValidationError) as caught:
            validate_answer(s,self.report(s,**changes))
        self.assertEqual((caught.exception.code,caught.exception.issue["field"]),(code,field))

    def test_plain_definition(self):
        validate_answer(self.s,self.report())
        validate_answer(self.s,self.report(analysis="电压不平衡度：反映三相电压的不对称程度。"))
        validate_answer(self.s,self.report(analysis="应进一步核对测量记录是否一致。"))

    def test_cited_percent_and_equivalent_operators(self):
        self.assertIn("100%",self.text)
        for text in [self.text,FORMULA,"电压不平衡度＝负序电压幅值／正序电压幅值×１００％。"]:
            with self.subTest(text=text):
                validate_answer(self.s,self.report(analysis=text))

    def test_unrelated_definition_is_not_hardcoded(self):
        # 独立合成的测试知识，用来检测实现是否只识别某一常量。
        hit=dict(self.s["knowledge_evidence"][0],content="测试系数定义是甲量与乙量之比乘以 37%。")
        case=dict(self.s,knowledge_evidence=[hit])
        validate_answer(case,self.report(case,analysis="测试系数=甲量/乙量×37%。"))
        self.reject("unsupported_number","analysis",case,analysis=FORMULA)

    def test_unsupported_percent_and_chinese_quantity(self):
        for text in [FORMULA.replace("100%","80%"),"电压不平衡度达到百分之八十。","电压不平衡度为０.３％。"]:
            self.reject("unsupported_number","analysis",analysis=text)
        self.reject("unsupported_number","advice",advice="建议核对阈值为100%的测量记录。")

    def test_right_number_wrong_relation(self):
        for text in ["电压不平衡度为正序电压幅值与负序电压幅值之比乘以100%。",
                     "本机组的电压不平衡度为100%。","电压不平衡度阈值为100%。",
                     "电压不平衡度为负序电压幅值与正序电压幅值之比除以100%。"]:
            self.reject("unsupported_number","analysis",analysis=text)

    def test_citation_map_from_actual_retrieval(self):
        s=self.run_script(completion(analysis=FORMULA),debug=True)
        self.assertEqual(s["citations"],{"K1":"power.balance#0001"})
        rec=s["validation_records"][0]
        self.assertEqual(rec["knowledge_map"],s["citations"])
        self.assertTrue(rec["validation_passed"])
        self.assertEqual(s["usage"]["llm_calls"],1)
        self.assertIn(FORMULA,s["final_answer"])

    def test_fabricated_and_uncited(self):
        for refs in [[],["K2"],["[K1]"],["power.balance#0001"],["K1","E3"]]:
            self.reject("invalid_citation","citations",citations=refs)
        other=dict(self.s["knowledge_evidence"][0],content="其他测点。",chunk_id="other#0001")
        s=dict(self.s,knowledge_evidence=self.s["knowledge_evidence"]+[other],
               knowledge_sources=self.s["knowledge_sources"]+[other])
        self.reject("unsupported_number","analysis",s,citations=["K2"],analysis=FORMULA)

    def test_denied_knowledge(self):
        s=dict(self.s,retrieval=[{"rejected":["power.balance#0001"]}])
        # 明确模拟模型仍然引用旧的 K1。若移除引用，公式也不能借用已拒绝的依据。
        self.reject("invalid_citation","citations",s,analysis=self.text,citations=["K1"])
        self.reject("unsupported_number","analysis",s,analysis=self.text,citations=[])

    def test_json_and_schema_are_distinct(self):
        for raw,code in [('{"facts":','invalid_json'),('{"facts":{},"facts":{}}','invalid_json'),
                         ('[]','schema_mismatch'),('{}','missing_required_field')]:
            with self.subTest(code=code,raw=raw):
                with self.assertRaises(ValidationError) as caught:
                    structured({"content":raw},REPORT)
                self.assertEqual(caught.exception.code,code)
        self.reject("schema_mismatch","citations",citations="K1")
        self.reject("schema_mismatch","report",unexpected=True)

    def test_missing_fields(self):
        incomplete=self.report()
        del incomplete["advice"]
        s=self.run_script(response(incomplete),completion(analysis=FORMULA))
        rec=s["validation_records"][0]
        self.assertEqual(rec["rejected_fields"],["advice"])
        self.assertEqual(rec["validation_stage"],"schema")
        facts=locks(self.s)
        del facts["lead_days"]
        self.reject("missing_required_field","facts.lead_days",facts=facts)

    def test_sensor_fabrication_and_event_numbers(self):
        for field,bad in [("sensor_ids",["sensor_999_std"]),("lead_days",555),("probability",1.0),("episodes",12)]:
            code="fact_mismatch" if field=="sensor_ids" else "unsupported_number"
            self.reject(code,"facts."+field,self.event,facts=dict(locks(self.event),**{field:bad}))
        self.reject("unsupported_number","analysis",analysis="测点重构误差达到3.91。")

    def test_fusion_override_and_missing_review(self):
        for key,val in [("fusion","normal"),("requires_human_review",False)]:
            self.reject("fusion_conflict","facts."+key,self.event,facts=dict(locks(self.event),**{key:val}))
        self.reject("fusion_conflict","analysis",self.event,analysis="各项证据的观察时段不同。")
        self.reject("fusion_conflict","analysis",self.event,analysis="这些证据无需人工复核。")
        self.reject("fusion_conflict","analysis",self.event,analysis="现有模型证据表明机组正常，人工复核可以省略。")

    def test_unverified_status_or_supplement(self):
        self.reject("unsupported_claim","analysis",analysis="模型检测结果为正常。")
        self.reject("unsupported_claim","analysis",analysis="转子轴承温度持续升高。")
        self.reject("unsupported_number","analysis",analysis=FORMULA+"本次测得100%。")
        self.reject("unverified_fault_diagnosis","analysis",analysis="并非不能证明设备故障。")

    def test_punctuation_and_invalid_content(self):
        validate_answer(self.s,self.report(analysis="三相电压测量记录（相角、幅值）应同步核对。"))
        self.reject("unsupported_claim","analysis",analysis="证据显示有变化。<script>")
        self.reject("unsupported_claim","advice",advice="请自行读取其他测点数据。")

    def test_diagnosis_and_standstill(self):
        for line in ["测点异常证明设备故障。","采样间断说明机组已停机。","证据表明设备损坏。"]:
            self.reject("unverified_fault_diagnosis","analysis",analysis=line)
        validate_answer(self.s,self.report(analysis="测点异常不能直接证明设备故障。"))
        validate_answer(self.s,self.report(analysis="采样间断不能证明机组停机。"))

    def test_repair_feedback_and_trace(self):
        def retry(payload):
            errors=decode(payload["messages"][1]["content"])["validation_errors"]
            self.assertEqual(errors[0]["code"],"unsupported_number")
            self.assertEqual(errors[0]["field"],"analysis")
            self.assertNotIn("88%",json.dumps(payload,ensure_ascii=False))
            return completion(analysis=FORMULA)(payload)
        s=self.run_script(completion(analysis="测量结果为88%。"),retry)
        self.assertNotIn("validation_debug",s)
        self.assertEqual(s["generation"],"mock")
        self.assertEqual((s["usage"]["regenerations"],s["usage"]["retries"]),(1,0))
        first,second=s["validation_records"]
        self.assertEqual(first["regeneration_reason"],"unsupported_number")
        self.assertEqual([first["llm_call_index"],second["llm_call_index"]],[1,2])
        self.assertTrue(second["validation_passed"])
        trace=read_trace(self.cfg.log_dir,s["run_id"])
        self.assertEqual([r["validation"] for r in trace if "validation" in r],[first,second])

    def test_double_failure_fallback(self):
        s=self.run_script(response("{"),completion(citations=["K999"]),debug=True)
        self.assertEqual(s["generation"],"rule")
        self.assertEqual(s["answer_errors"],["invalid_json","invalid_citation"])
        self.assertEqual(s["fallback_reasons"],["invalid_answer"])
        self.assertEqual(s["validation_records"][-1]["fallback_reason"],"invalid_answer")
        self.assertEqual(s["validation_debug"][0]["parse_result"],"unavailable")
        self.assertEqual(s["usage"]["fallbacks"],1)
        self.assertEqual(s["usage"]["llm_calls"],2)

    def test_debug_is_redacted_and_not_logged(self):
        s=self.run_script(completion(analysis="Authorization: Bearer fixture-private",
                                     advice="SCADA,13.4,15.8,18.3",private_header="masked-input"),
                          completion(analysis=FORMULA),debug=True)
        self.assertEqual(len(s["validation_debug"]),2)
        self.assertEqual(s["validation_debug"][0]["answer"]["analysis"],"[已隐藏]")
        trace=json.dumps(read_trace(self.cfg.log_dir,s["run_id"]),ensure_ascii=False)
        self.assertNotIn("validation_debug",trace)
        self.assertNotIn(FORMULA,trace)
        for marker in ("fixture-private","SCADA,13","masked-input","Authorization"):
            self.assertNotIn(marker,json.dumps(s,ensure_ascii=False))

    def test_transport_retry_is_not_regeneration(self):
        s=self.run_script(TimeoutError(),completion(analysis=FORMULA))
        self.assertEqual([r["llm_call_index"] for r in s["validation_records"]],[2])
        self.assertEqual((s["usage"]["retries"],s["usage"]["regenerations"]),(1,0))
