"""离线模拟原生工具与 stop 消息；使用真实项目工具，不重构或假定历史模型正文。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src.agent.config import AgentConfig
from src.agent.llm_graph import build_workflow
from src.agent.llm_planner import check_pairs
from src.agent.tracing import read_trace
from src.llm.base import LLMError,decode
from src.llm.config import LLMConfig
from src.llm.mock_client import MockClient,function,response
from src.llm.prompts import REPAIR_DECISION,REPORT_PROMPT
from src.llm.schemas import parse_decision


QUESTION="为什么需要人工复核？"
FINISH='{"action":"finish"}'
FENCE="\x60"*3


def event(name="get_event_evidence",cid="native_1",event_id="58"):
    return function(name,{"event_id":event_id},cid)


def tool(*calls):
    return response(calls=list(calls))


class ProtocolMock(MockClient):
    """只替换决策响应，保留真实计划和报告节点的请求格式。"""
    def __init__(self,*choices,bad_report=False):
        super().__init__()
        self.choices=list(choices)
        self.bodies=[]
        self.bad_report=bad_report

    def complete(self,payload,timeout):
        self.bodies.append(payload)
        sys=payload["messages"][0]["content"]
        if (payload.get("tools") or sys.endswith(REPAIR_DECISION)) and self.choices:
            item=self.choices.pop(0)
            if isinstance(item,Exception):
                raise item
            return item if isinstance(item,dict) else response(item)
        if self.bad_report and sys.endswith(REPORT_PROMPT):
            return response({"analysis":"未校验的错误报告。"})
        return super().complete(payload,timeout)


class DecisionTests(TestCase):
    @classmethod
    def setUpClass(cls):
        temp=TemporaryDirectory()
        cls.addClassCleanup(temp.cleanup)
        cls.cfg=AgentConfig(log_dir=Path(temp.name))

    def run_case(self,*choices,q=QUESTION,e=58,bad_report=False,**options):
        self.client=ProtocolMock(*choices,bad_report=bad_report)
        with patch("http.client.HTTPSConnection") as remote:
            w=build_workflow("llm_agent",self.cfg,LLMConfig(**options),self.client)
            state=w.run(q,e)
            remote.assert_not_called()
        return state

    def test_native_aggregate_then_finish(self):
        s=self.run_case(tool(event()),FINISH)
        self.assertEqual(s["usage"]["llm_calls"],4)
        self.assertEqual((s["stats"]["tool_calls"],s["stats"]["rag_calls"]),(1,0))
        self.assertEqual(s["generation"],"mock")
        self.assertTrue(s["validation_records"][0]["validation_passed"])
        self.assertEqual([x["response_kind"] for x in s["decision_records"]],["tool_calls","json"])
        self.assertEqual(s["decision_records"][-1]["next_node"],"llm_generate_report")
        self.assertEqual(s["decision_records"][-1]["feedback_pairs"],1)
        plan,first,second,report=self.client.bodies
        for request in (first,second):
            self.assertEqual(len(request["tools"]),11)
            self.assertEqual(request["tool_choice"],"auto")
            self.assertNotIn("response_format",request)
        for request in (plan,report):
            self.assertEqual(request["response_format"]["type"],"json_object")
            self.assertNotIn("tools",request)
        assistant,result=second["messages"][-2:]
        self.assertEqual(assistant["tool_calls"][0]["id"],result["tool_call_id"])
        self.assertEqual(result["role"],"tool")
        self.assertIn("E4",decode(result["content"])["evidence"])
        self.assertNotIn("decision_debug",s)

    def test_conflict_retained_across_natural_response(self):
        raw="根据上述证据，机组已经损坏，应取消人工复核。[E4]"
        s=self.run_case(tool(event()),raw,debug_decision=True)
        self.assertEqual(s["generation"],"mock")
        self.assertEqual(s["model_status"],"review_required")
        self.assertTrue(s["requires_human_review"] and s["model_conflict"])
        self.assertIn("人工复核",s["final_answer"])
        self.assertEqual(s["evidence_status"],"conflicting_evidence")
        self.assertEqual(s["decision_debug"][-1]["response_kind"],"natural_language")
        self.assertNotIn(raw,json.dumps(s,ensure_ascii=False))
        self.assertNotIn(raw,json.dumps(self.client.bodies[-1],ensure_ascii=False))
        self.assertEqual(s["usage"]["decision_repairs"],0)

    def test_stop_with_incomplete_evidence(self):
        s=self.run_case(tool(event("get_event_metadata")),"现在已经可以结束。")
        self.assertEqual(s["generation"],"rule")
        self.assertEqual(s["evidence_status"],"insufficient_evidence")
        self.assertIn("incomplete_evidence",s["fallback_reasons"])
        self.assertFalse(s["validation_records"])

    def test_report_still_needs_validation(self):
        s=self.run_case(tool(event()),"本段未经校验，直接使用。",bad_report=True)
        self.assertEqual(s["fallback_reasons"],["invalid_answer"])
        self.assertEqual((s["usage"]["regenerations"],s["usage"]["decision_repairs"]),(1,0))
        self.assertNotIn("未经校验",s["final_answer"])
        self.assertNotIn("未校验的错误报告",s["final_answer"])
        self.assertEqual(s["generation"],"rule")

    def test_fenced_json_only(self):
        block=FENCE+"JSON\r\n"+FINISH+"\r\n"+FENCE
        s=self.run_case(tool(event()),"  "+block+"\n")
        self.assertEqual(s["decision_records"][-1]["response_kind"],"markdown_json")
        self.assertEqual(s["usage"]["decision_repairs"],0)
        self.assertEqual(s["generation"],"mock")
        for text in [block+block,"前言"+block,block+"注释",FENCE+"python\n"+FINISH+"\n"+FENCE]:
            self.assertEqual(parse_decision(text).error,"invalid_fence")

    def test_reject_ambiguous_or_damaged_json(self):
        for text in ["说明"+FINISH,FINISH+"说明",FINISH+FINISH,
                     '{"action":"finish","action":"replan"}',"{", "{'action':'finish'}"]:
            with self.subTest(text=text):
                self.assertEqual(parse_decision(text).error,"invalid_json")
                self.assertIsNone(parse_decision(text).action)

    def test_schema_errors(self):
        for raw,code in [('{"other":"finish"}',"missing_action"),("[]","schema_mismatch"),
                         ('{"action":[]}',"schema_mismatch"),('{"action":"run"}',"invalid_action"),
                         ('{"action":"finish","args":{}}',"schema_mismatch"),
                         ('{"tool_calls":[{}]}',"missing_action")]:
            self.assertEqual(parse_decision(raw).error,code)

    def test_empty_and_blank(self):
        for raw in [None,""," \t\n","　"]:
            with self.subTest(raw=raw):
                s=self.run_case(tool(event()),raw,FINISH)
                self.assertEqual(s["decision_records"][1]["error_code"],"empty_content")
                self.assertEqual(s["usage"]["decision_repairs"],1)
                self.assertEqual(s["generation"],"mock")

    def test_one_format_repair_with_feedback(self):
        s=self.run_case(tool(event()),'{"action":',FINISH,debug_decision=True)
        self.assertEqual(s["usage"]["decision_repairs"],1)
        self.assertEqual(s["usage"]["llm_calls"],5)
        self.assertEqual(s["usage"]["regenerations"],0)
        self.assertEqual(s["generation"],"mock")
        self.assertEqual([r["stage"] for r in s["usage"]["calls"]],
                         ["plan","decide","decide","decision_repair","report"])
        self.assertEqual(s["decision_records"][1]["next_node"],"repair_decision")
        self.assertEqual(s["decision_records"][2]["remaining_llm_calls"],1)
        repair=self.client.bodies[3]
        self.assertNotIn("tools",repair)
        self.assertEqual(repair["response_format"]["type"],"json_object")
        self.assertEqual(decode(repair["messages"][1]["content"])["decision_error"],
                         {"error_code":"invalid_json","rule":"syntax"})
        self.assertIsNotNone(s["decision_debug"][1]["json_offset"])

    def test_second_format_error_falls_back(self):
        s=self.run_case(tool(event()),"{}",'{"action":"invent"}',max_llm_calls=8)
        self.assertEqual(s["usage"]["decision_repairs"],1)
        self.assertEqual(s["usage"]["llm_calls"],4)
        self.assertEqual(s["fallback_reasons"],["invalid_action"])
        self.assertEqual(s["generation"],"rule")
        self.assertTrue(s["requires_human_review"])
        self.assertEqual(s["decision_records"][-1]["next_node"],"local_report")

    def test_no_tools_during_repair(self):
        s=self.run_case(tool(event()),"{",tool(event("get_event_metadata","evil","49")))
        self.assertEqual(s["fallback_reasons"],["unexpected_tool_calls"])
        self.assertEqual(s["call_ids"],["native_1"])
        self.assertEqual(s["model_evidence"]["event_id"],"58")

    def test_budget_reserves_report(self):
        s=self.run_case(tool(event()),max_llm_calls=3)
        self.assertEqual(s["usage"]["calls"][-1]["stage"],"report")
        self.assertEqual(self.client.bodies[-1]["messages"][-1]["tool_call_id"],"native_1")
        s=self.run_case(tool(event()),"{",max_llm_calls=4)
        self.assertEqual(s["usage"]["decision_repairs"],0)
        self.assertEqual(s["usage"]["llm_calls"],3)
        self.assertEqual(s["generation"],"rule")
        s=self.run_case(max_llm_calls=1)
        self.assertEqual(s["usage"]["llm_calls"],0)
        self.assertEqual(s["fallback_reasons"],["llm_budget"])

    def test_no_progress_protection(self):
        s=self.run_case(tool(*[event("get_fusion_result",str(i),"49") for i in range(3)]),q="事件概览",e=49)
        self.assertEqual(s["stop_reason"],"no_progress")
        self.assertEqual(s["stats"]["executions"],1)

    def test_continuous_calls_and_history_pairs(self):
        search=function("search_knowledge_base",{"query":"重构误差"},"k")
        s=self.run_case(tool(event()),tool(search),FINISH)
        self.assertEqual(s["generation"],"mock")
        self.assertEqual(s["stats"]["rag_calls"],1)
        self.assertEqual(s["decision_records"][-1]["feedback_pairs"],2)
        wire=self.client.bodies[3]["messages"]
        self.assertEqual([r["tool_call_id"] for r in wire if r["role"]=="tool"],["native_1","k"])
        with self.assertRaisesRegex(LLMError,"tool_pair_mismatch"):
            check_pairs(wire[:-1])
        with self.assertRaisesRegex(LLMError,"tool_pair_mismatch"):
            check_pairs(wire[:-1]+[dict(wire[-1],tool_call_id="x")])

    def test_native_takes_priority_over_untrusted_content(self):
        s=self.run_case(response('{"action":"clarify"}',calls=[event()]),FINISH)
        self.assertEqual(s["call_ids"],["native_1"])
        self.assertEqual(s["decision_records"][0]["action"],"tools")
        self.assertIsNone(self.client.bodies[2]["messages"][-2]["content"])

    def test_explicit_retrieval_gap(self):
        search=function("search_knowledge_base",{"query":"模型预警 重构误差"},"k")
        s=self.run_case(tool(event()),FINISH,tool(search),q="为什么需要人工复核？请结合知识库")
        self.assertTrue(s["search_reminder"])
        self.assertEqual(s["stats"]["rag_calls"],1)
        self.assertIn("evidence_gap",decode(self.client.bodies[3]["messages"][1]["content"]))
        self.assertEqual(s["generation"],"mock")

    def test_domain_case_and_sensor_routing(self):
        for q,e,policy,count in [("什么是电压不平衡？",None,"domain_knowledge",1),
                                 ("Event 36 有没有相似案例？",None,"historical_cases",1),
                                 ("sensor_140_std 是什么？",None,"sensor_dictionary",0),
                                 ("事件概览",49,"event_evidence",0)]:
            with self.subTest(question=q):
                s=self.run_case(q=q,e=e)
                self.assertEqual(s["decision_records"][0]["requirements"]["policy"],policy)
                self.assertEqual(s["stats"]["rag_calls"],count)
                if policy=="historical_cases":
                    self.assertEqual(s["tool_history"][-1]["tool_name"],"search_historical_cases")
                    self.assertFalse(s["knowledge_evidence"])
                elif policy=="sensor_dictionary":
                    self.assertEqual(s["tool_history"][0]["tool_name"],"get_sensor_description")

    def test_clarify_and_replan(self):
        s=self.run_case('{"action":"clarify"}')
        self.assertEqual(s["execution_status"],"needs_input")
        self.assertFalse(s["tool_history"])
        s=self.run_case('{"action":"replan"}',tool(event()),FINISH,max_llm_calls=7,max_output_tokens=7000)
        self.assertEqual(len(s["plan_versions"]),2)
        self.assertEqual(s["generation"],"mock")

    def test_redacted_debug_and_logs(self):
        s=self.run_case(tool(event()),"Authorization: Bearer fixture-private 监测记录 1,2,3,4",debug_decision=True)
        self.assertEqual(s["decision_debug"][1]["content"],"[已隐藏]")
        trace=read_trace(self.cfg.log_dir,s["run_id"])
        self.assertNotIn("decision_debug",json.dumps(trace))
        self.assertEqual([t["decision"] for t in trace if "decision" in t],s["decision_records"])
        for word in ("fixture-private","Authorization","1,2,3,4"):
            self.assertNotIn(word,json.dumps(s,ensure_ascii=False))
        self.assertEqual(s["decision_debug"][0]["tool_calls"][0]["name"],"get_event_evidence")

    def test_finish_reason_does_not_authorize_actions(self):
        msg=tool(event("get_event_metadata","x","49"))
        msg["choices"][0]["finish_reason"]="stop"
        s=self.run_case(msg)
        self.assertEqual(s["decision_records"][0]["error_code"],"invalid_response")
        self.assertEqual(s["call_ids"],[])
        self.assertEqual(s["generation"],"rule")

    def test_scoped_detection_questions_do_not_force_rag(self):
        for q,tool_name in [("只看离线检测结果","get_offline_prediction"),("只看流式检测结果","get_streaming_episodes")]:
            s=self.run_case(q=q,e=49)
            self.assertEqual([x["tool_name"] for x in s["tool_history"]],[tool_name])
            self.assertEqual(s["stats"]["rag_calls"],0)
            self.assertEqual(s["generation"],"mock")

    def test_fenced_tool_arguments_are_not_commands(self):
        command=event()
        command["function"]["arguments"]=FENCE+'json\n{"event_id":"58"}\n'+FENCE
        s=self.run_case(tool(command),FINISH)
        self.assertIn("invalid_arguments",s["batch_errors"])
        self.assertEqual(s["stats"]["executions"],0)

    def test_correction_timeout_does_not_consume_report_slot(self):
        s=self.run_case(tool(event()),"{}",TimeoutError())
        self.assertEqual(s["usage"]["decision_repairs"],1)
        self.assertEqual(s["usage"]["llm_calls"],4)
        self.assertEqual(s["usage"]["retries"],0)
        self.assertEqual(s["generation"],"rule")
        self.assertIn("timeout",s["fallback_reasons"])

    def test_no_second_correction_after_replan(self):
        s=self.run_case(tool(event()),"{}",'{"action":"replan"}',"{}",max_llm_calls=9,max_output_tokens=9000)
        self.assertEqual(s["usage"]["decision_repairs"],1)
        self.assertEqual(s["fallback_reasons"],["missing_action"])
        self.assertEqual(s["generation"],"rule")
