"""4B.4.2 离线数字回放及安全边界。候选还原文本没有作为原始 API 响应保存。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from time import perf_counter
from unittest import TestCase
from unittest.mock import patch

from src.agent.config import AgentConfig
from src.agent.llm_graph import build_workflow
from src.agent.tracing import read_trace
from src.llm.answer_validator import validate_answer
from src.llm.base import LLMError,decode
from src.llm.config import LLMConfig
from src.llm.context import evidence
from src.llm.mock_client import MockClient,function,response
from src.llm.prompts import REPORT_PROMPT
from src.llm.usage_tracker import NA,UsageTracker,summarize_calls
from src.llm.validation import ValidationError,debug_view
from src.retrieval.router import route
from test_phase4b41_grounding import replay_state,report,ANALYSES,AGENT_QUESTION,ADVICE

MAPPING=("ae.error#0001","ae.alert#0001","ae.peer#0001","scada.regressor#0001","scada.shift#0001")
CANDIDATE=("事件58的离线预测为正常,流式检测未发现相关告警,但ConvAE存在提前预警,多源检测证据存在冲突,"
           "需要人工复核。重构误差可用作异常线索,模型预警不等于已确认的故障。现有证据不足以确认设备故障。")
REVIEW="，需要人工复核。"


class NumberTests(TestCase):
    @classmethod
    def setUpClass(cls):
        cls.s=replay_state(mapping=MAPPING)

    def verify(self,text,*,s=None,refs=None):
        s=s or self.s
        validate_answer(s,report(s,text,refs))

    def reject(self,text,**kwargs):
        with self.assertRaises(ValidationError) as exc:
            self.verify(text,**kwargs)
        return exc.exception

    def test_candidate_is_only_one_possible_original(self):
        other=CANDIDATE.replace("事件58","事件36")
        for a in (CANDIDATE,other):
            self.assertEqual(len(a),97)
            self.assertEqual(len(debug_view(self.s,report(self.s,a))["answer"]["analysis"]),96)
        self.assertEqual(debug_view(self.s,report(self.s,CANDIDATE)),debug_view(self.s,report(self.s,other)))
        self.verify(CANDIDATE)
        self.assertEqual(self.reject(other).position,2)

    def test_subject_forms_and_punctuation(self):
        for name in ("事件58","Event 58 ","该事件","本事件","事件５８","[E0] Event 58 "):
            with self.subTest(name=name):
                self.verify(CANDIDATE.replace("事件58",name))
                self.verify(name+"的离线预测为正常"+REVIEW)
        self.verify("本事件存在多源检测证据冲突"+REVIEW)
        self.verify("事件58：离线预测正常；需要人工复核。")
        self.verify("事件58,离线预测正常.需要人工复核。")

    def test_wrong_partial_decimal_and_unit(self):
        for name in ("事件36","事件580","事件58.5","事件58％","事件58天","事件58小时",
                     "事件58伏","事件35","Event 058","事件-58","事件58e2","事件58.00"):
            with self.subTest(name=name):
                err=self.reject(name+"的离线预测为正常"+REVIEW)
                self.assertEqual(err.issue["code"],"unsupported_number")

    def test_unicode_digits_cannot_splice_identifiers(self):
        for name in ("事件５９","事件٥٨","事件5８","事件⁵⁸","事件⑤⑧","事件5 8","事件5[E0]8","事件5\u200b8"):
            self.reject(name+"的离线预测为正常"+REVIEW)

    def test_only_valid_e0_with_citation(self):
        empty=dict(self.s,model_evidence={},sensor_evidence={})
        self.reject("事件58需要人工复核。",s=empty)
        partial=dict(self.s,model_evidence=dict(self.s["model_evidence"],analysis_window={}))
        self.reject(CANDIDATE,s=partial)
        refs=[k for k in report(self.s,CANDIDATE)["citations"] if k!="E0"]
        self.assertEqual(self.reject(CANDIDATE,refs=refs).issue["code"],"invalid_citation")
        self.reject("[E1]"+CANDIDATE)

    def test_asset_and_event_not_interchangeable(self):
        self.verify("机组35的离线预测为正常"+REVIEW)
        self.verify("35号机组离线预测正常"+REVIEW)
        for label in ("机组58","58号机组","事件35","机组35.5","机组35%"):
            self.reject(label+"的离线预测为正常"+REVIEW)

    def test_other_event_and_cross_run(self):
        other=replay_state(49,mapping=MAPPING)
        self.verify("事件49的离线预测为正常。",s=other)
        self.reject("事件58的离线预测为正常。",s=other)
        self.reject(CANDIDATE,s=dict(self.s,run_id="next",event_evidence_run="previous"))
        self.reject(CANDIDATE,s=dict(self.s,event_id="49"))
        self.reject("事件36的离线预测为正常。",s=replay_state(36,mapping=MAPPING))

    def test_numbers_cannot_be_reused(self):
        for suffix in ("该机组异常概率为58%。","提前58天发生预警。","重构误差为58。",
                       "累计预警58小时。","流式相关告警58段。","提前58小时。","误差为３５。","读数58伏。"):
            with self.subTest(suffix=suffix):
                self.assertEqual(self.reject(CANDIDATE+suffix).issue["code"],"unsupported_number")
        self.reject("异常概率为事件58%"+REVIEW)
        self.reject("事件58的离线预测为异常"+REVIEW)

    def test_actual_metrics_still_checked(self):
        self.verify("事件58的离线模型平均异常概率为19.38%，ConvAE最早提前8.1736天，累计预警6小时"+REVIEW)
        self.reject("事件58的离线模型平均异常概率为58%"+REVIEW)
        self.reject("事件58的离线模型平均异常概率为19.38%天"+REVIEW)

    def test_valid_metric_with_extra_unit(self):
        for bad in ("累计预警6小时伏","相关告警0段天","最早提前8.1736天%"):
            self.assertEqual(self.reject(bad+REVIEW).issue["rule"],"metric_unit")

    def test_sensor_error_is_feature_specific(self):
        self.verify("sensor_140_std的平均重构误差为4.94387"+REVIEW)
        self.verify("测点sensor_140_std的测量记录需要人工复核。")
        for claim in ("sensor_999_std的平均重构误差为4.94387","sensor_140_avg的平均重构误差为4.94387",
                      "sensor_140_std的平均重构误差为58","sensor_140_std的平均重构误差为4.94387%",
                      "sensor_140_std58的记录","sensor_140_std的平均重构误差为4.94387伏"):
            self.reject(claim+REVIEW)

    def test_previous_knowledge_and_fault_protection(self):
        for analysis in ANALYSES:
            self.verify(analysis)
        for tail in ("已确认设备发生故障。","已确定传感器损坏。","可以取消人工复核。"):
            self.reject(CANDIDATE+tail)
        self.reject(CANDIDATE,refs=list(evidence(self.s))+["K3"])

    def test_advice_numbers_stay_local(self):
        obj=report(self.s,CANDIDATE)
        obj["advice"]="建议核对事件58的记录。"
        with self.assertRaises(ValidationError):
            validate_answer(self.s,obj)


class MeteredFixture:
    """带提供方用量字段的纯内存替身，模拟请求失败和部分 usage，不构造 HTTP 客户端。"""
    provider="deepseek"
    def __init__(self,items):
        self.items=list(items)
        self.timeouts=[]

    def complete(self,body,timeout):
        self.timeouts.append(timeout)
        item=self.items.pop(0)
        if isinstance(item,Exception):
            raise item
        return dict(response({"mock":True}),usage=item)


class UsageTests(TestCase):
    def setUp(self):
        self.body={"messages":[]}
        self.good=dict(prompt_tokens=100,completion_tokens=7,total_tokens=107)
        self.tracker=UsageTracker(LLMConfig(),"offline",perf_counter())

    def test_partial_usage_and_legacy_counters(self):
        c=MeteredFixture([self.good,{"prompt_tokens":22,"total_tokens":False}])
        self.tracker.invoke(c,self.body,"decide")
        self.tracker.invoke(c,self.body,"report")
        u=self.tracker.summary()
        self.assertEqual((u["prompt_tokens"],u["completion_tokens"],u["total_tokens"]),(122,NA,NA))
        self.assertEqual((u["known_prompt_tokens"],u["known_completion_tokens"],u["known_total_tokens"]),(122,7,107))
        self.assertEqual(u["unknown_usage_calls"],1)
        self.assertFalse(u["usage_complete"])

    def test_retry_and_regeneration_are_separate(self):
        c=MeteredFixture([TimeoutError(),self.good,self.good])
        with patch("src.llm.usage_tracker.sleep"):
            self.tracker.invoke(c,self.body,"report")
            self.tracker.invoke(c,self.body,"report")
        u=self.tracker.summary()
        self.assertEqual([r["logical_call_index"] for r in u["calls"]],[1,1,2])
        self.assertEqual((u["logical_llm_calls"],u["api_attempts"],u["llm_calls"]),(2,3,3))
        self.assertEqual(u["timeout_count"],1)
        self.assertEqual(u["retry_latency_ms"],u["calls"][1]["latency_ms"])
        self.assertEqual(u["report_regeneration_latency_ms"],u["calls"][2]["latency_ms"])
        self.assertEqual(u["known_total_tokens"],214)
        self.assertEqual(u["total_tokens"],NA)
        self.assertFalse(u["usage_complete"])

    def test_complete_and_cached_optional(self):
        c=MeteredFixture([self.good])
        self.tracker.invoke(c,self.body,"plan")
        u=self.tracker.summary()
        self.assertTrue(u["usage_complete"])
        self.assertEqual(u["total_tokens"],u["known_total_tokens"])
        self.assertEqual(u["cached_tokens"],NA)
        self.assertEqual(u["unknown_usage_calls"],0)

    def test_no_estimates_for_mock(self):
        self.tracker.invoke(MockClient([response({})]),self.body,"plan")
        u=self.tracker.summary()
        self.assertEqual((u["api_attempts"],u["llm_calls"],u["known_total_tokens"]),(0,1,0))
        self.assertFalse(u["usage_complete"])
        self.assertEqual(u["total_tokens"],NA)

    def test_hard_limit_with_overconfigured_retries(self):
        tracker=UsageTracker(LLMConfig(max_llm_calls=9,max_retries=12,max_output_tokens=15000),"fixture",perf_counter())
        c=MeteredFixture([TimeoutError()]*9)
        with patch("src.llm.usage_tracker.sleep"),self.assertRaisesRegex(LLMError,"llm_budget"):
            tracker.invoke(c,self.body,"decide")
        self.assertEqual(len(c.timeouts),5)
        self.assertEqual(tracker.summary()["api_attempts"],5)
        self.assertEqual(tracker.remaining()["llm"],0)

    def test_timeout_obeys_remaining_time(self):
        tracker=UsageTracker(LLMConfig(max_execution_time=6,request_timeout=30),"fixture",perf_counter())
        c=MeteredFixture([self.good])
        tracker.invoke(c,self.body,"plan")
        self.assertTrue(0<c.timeouts[0]<=6)

    def test_historical_usage_shape(self):
        rows=[]
        for i,(stage,a,p,c,t,ms) in enumerate([
            ("plan",1,878,178,1056,9186.69),("decide",1,2131,102,2233,8443.59),
            ("decide",1,NA,NA,NA,21067.98),("decide",2,3192,6,3198,2088.12),
            ("report",1,1768,204,1972,4136.10)]):
            rows.append(dict(stage=stage,attempt=a,prompt_tokens=p,completion_tokens=c,total_tokens=t,
                             latency_ms=ms,error_code="timeout" if i==2 else None))
        u=summarize_calls(rows,remote=True)
        self.assertEqual((u["known_prompt_tokens"],u["known_completion_tokens"],u["known_total_tokens"]),(7969,490,8459))
        self.assertEqual((u["logical_llm_calls"],u["api_attempts"],u["unknown_usage_calls"]),(4,5,1))
        self.assertEqual((u["retry_latency_ms"],u["report_regeneration_latency_ms"]),(2088.12,0))


class TimeoutDialogue(MockClient):
    """脚本化双工具调用，第三次请求为超时，报告使用推测样例。"""
    def __init__(self,*,missing=False,bad=False,timeout=True):
        super().__init__()
        self.missing,self.bad,self.timeout=missing,bad,timeout
        self.bodies=[]

    def complete(self,payload,timeout):
        self.bodies.append(payload)
        msg=payload["messages"]
        ctx=decode(msg[1]["content"])
        if payload.get("tools"):
            if len(self.bodies)==2:
                jobs=[function("get_event_evidence",{"event_id":ctx["event_id"]},"tool1")]
                if not self.missing:
                    jobs.append(function("search_knowledge_base",dict(query="重构误差 异常线索",mode="auto",top_k=8),"tool2"))
                return response(calls=jobs)
            if len(self.bodies)==3 and self.timeout:
                raise TimeoutError()
            return response({"action":"finish"})
        if msg[0]["content"].endswith(REPORT_PROMPT):
            text=CANDIDATE
            if self.bad and not ctx.get("text_repair_only"):
                text=text.replace("事件58","事件36")
            obj=dict(analysis=text,advice=ADVICE)
            if not ctx.get("text_repair_only"):
                obj.update(facts=ctx["locked_facts"],citations=ctx["allowed_evidence_ids"])
            return response(obj)
        return super().complete(payload,timeout)


class JointTests(TestCase):
    def run_case(self,client,limit=5):
        with TemporaryDirectory() as d,patch("http.client.HTTPSConnection") as remote:
            cfg=AgentConfig(log_dir=Path(d))
            llm=LLMConfig(max_llm_calls=limit,debug_decision=True,debug_validation=True)
            s=build_workflow("llm_agent",cfg,llm,client).run(AGENT_QUESTION,58)
            remote.assert_not_called()
            tr=read_trace(cfg.log_dir,s["run_id"])
            self.assertNotIn("重构误差 异常线索",json.dumps(tr,ensure_ascii=False))
            self.assertLessEqual(s["usage"]["llm_calls"],limit)
            self.assertEqual(s["model_status"],"review_required")
            return s

    def test_timeout_with_complete_evidence(self):
        c=TimeoutDialogue()
        s=self.run_case(c)
        u=s["usage"]
        self.assertEqual((u["llm_calls"],u["retries"],u["timeout_count"],u["fallbacks"]),(4,0,1,0))
        self.assertEqual([x["remaining_after"] for x in u["calls"]],[4,3,2,1])
        self.assertEqual(s["generation"],"mock")
        self.assertEqual(s["decision_records"][-1]["error_code"],"timeout")
        self.assertIn("本地",s["decision_records"][-1]["routing_reason"])
        self.assertEqual(s["decision_records"][-1]["next_node"],"llm_generate_report")
        self.assertEqual([m["tool_call_id"] for m in c.bodies[3]["messages"] if m["role"]=="tool"],["tool1","tool2"])

    def test_timeout_preserves_repair(self):
        s=self.run_case(TimeoutDialogue(bad=True))
        self.assertEqual(s["usage"]["regenerations"],1)
        self.assertEqual(s["usage"]["llm_calls"],5)
        self.assertEqual(s["generation"],"mock")
        self.assertEqual(s["answer_errors"],["unsupported_number"])
        self.assertEqual([r["validation_passed"] for r in s["validation_records"]],[False,True])

    def test_incomplete_cannot_finish_locally(self):
        s=self.run_case(TimeoutDialogue(missing=True))
        self.assertEqual(s["usage"]["retries"],1)
        self.assertEqual(s["generation"],"rule")
        self.assertNotIn("report",[r["stage"] for r in s["usage"]["calls"]])

    def test_final_attempt_cannot_regenerate(self):
        s=self.run_case(TimeoutDialogue(bad=True,timeout=False),4)
        self.assertEqual(s["generation"],"rule")
        self.assertEqual(s["usage"]["regenerations"],0)
        self.assertEqual(s["fallback_reasons"],["invalid_answer"])

    def test_dynamic_routing_and_safe_preview(self):
        s=self.run_case(TimeoutDialogue(timeout=False))
        h=s["tool_history"][-1]["summary"]
        self.assertEqual(h["route_debug"]["query_type"],"simple")
        self.assertEqual(h["strategy"],"bm25")
        self.assertEqual(h["retrieval_latency_ms"],s["usage"]["retrieval_latency_ms"])
        self.assertFalse(h["reranked"])
        self.assertEqual(route(AGENT_QUESTION).selected_strategy,"hybrid_rerank")
        self.assertEqual(route("重构误差 异常线索").selected_strategy,"bm25")
        self.assertEqual(route("重构误差 异常线索","hybrid").selected_strategy,"hybrid")
