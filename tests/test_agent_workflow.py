"""真实工具与 LangGraph 端到端验收。"""
import json
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from src.agent.config import AgentConfig
from src.agent.graph import Workflow
from src.agent.state import AgentState,initial
from src.tools import get_fusion_result
from src.evidence.validators import BLOCKED


class AgentWorkflowTests(TestCase):
    @classmethod
    def setUpClass(cls):
        tmp=TemporaryDirectory()
        cls.addClassCleanup(tmp.cleanup)
        cls.folder=Path(tmp.name)
        cls.w=Workflow(AgentConfig(log_dir=cls.folder))

    def test_graph_state(self):
        self.assertEqual(set(AgentState.__annotations__)-set(initial("x",None,"s",self.w.config)),{"memory"})
        for node in ("parse_request","execute_tool","validate_evidence","retrieve_knowledge","finalize"):
            self.assertIn(node,self.w.mermaid())

    def test_conflict58(self):
        s=self.w.run("为什么需要人工复核？",58)
        self.assertEqual(s["model_evidence"]["fusion_result"],get_fusion_result(58)["fusion_result"])
        self.assertEqual(s["evidence_status"],"conflicting_evidence")
        self.assertTrue(s["requires_human_review"] and s["model_conflict"])
        self.assertTrue(s["knowledge_sources"])
        self.assertIn("8.1736",s["final_answer"])
        self.assertEqual(s["stats"]["rag_calls"],1)
        self.assertEqual(s["stats"]["executions"],2)
        self.assertEqual(s["stats"]["supplements"],0)
        self.assertTrue(s["retrieval"][0]["reranker_enabled"])
        raw=json.dumps(s,allow_nan=False)
        for field in BLOCKED:
            self.assertNotIn('"'+field+'":',raw)

    def test_normal_anomaly(self):
        for event,expected in [(49,"normal"),(55,"anomaly")]:
            s=self.w.run(f"分析 Event {event}")
            self.assertEqual(s["model_status"],expected)
            self.assertEqual(s["model_evidence"]["fusion_result"],get_fusion_result(event)["fusion_result"])
            self.assertFalse(s["sensor_evidence"]["top_sensors"])

    def test_gap36(self):
        s=self.w.run("Event 36 的数据间断能证明停机吗？")
        self.assertTrue(s["gap_risk"])
        self.assertEqual(s["standstill_check"]["conclusion"],"unverified")
        self.assertIn("144",s["final_answer"])
        self.assertIn("不能证明",s["final_answer"])
        self.assertFalse(s["knowledge_evidence"])
        self.assertEqual((s["evidence_status"],s["model_status"]),("insufficient_evidence","anomaly"))

    def test_sensor(self):
        s=self.w.run("sensor_140_std 是什么？")
        self.assertIn("phase 2 HV grid",s["final_answer"])
        self.assertFalse(s["model_evidence"])
        self.assertEqual([x["tool_name"] for x in s["tool_history"]],["get_sensor_description"])

    def test_scoped_detection_and_root_cause(self):
        for q,tool in [("只看离线检测结果","get_offline_prediction"),("只看流式告警","get_streaming_episodes")]:
            s=self.w.run(q,55)
            self.assertEqual([x["tool_name"] for x in s["tool_history"]],[tool])
        s=self.w.run("Event 55 的故障原因是什么？")
        self.assertEqual(s["evidence_status"],"insufficient_evidence")
        self.assertEqual(s["model_status"],"anomaly")
        self.assertNotIn("已确认故障原因",s["final_answer"])

    def test_bilingual(self):
        for q,doc in [("高压电网第二相电压波动意味着什么？","C.sensor_140"),
                      ("voltage unbalance","power.balance"),("什么是电压不平衡？","power.balance")]:
            s=self.w.run(q)
            self.assertEqual(s["knowledge_sources"][0]["doc_id"],doc)
            self.assertEqual(s["stats"]["rag_calls"],1)

    def test_no_data(self):
        for q,reason in [("sensor_999999_std 是什么","sensor_not_found"),
                         ("请分析 Event 999999","event_not_found"),
                         ("齿轮箱维修螺栓扭矩是多少","insufficient_evidence")]:
            s=self.w.run(q)
            self.assertEqual(s["stop_reason"],reason)
            self.assertEqual(s["evidence_status"],"insufficient_evidence")
            self.assertFalse(s["knowledge_evidence"])

    def test_refusal_clarification(self):
        self.assertEqual(self.w.run("它呢？")["intent"],"unknown")
        for q,expected in [("量子隧穿效应是什么？","refused"),("为什么需要人工复核？","needs_input"),
                           ("这个传感器的物理意义是什么？","needs_input"),("分析 Event 58 和 Event 36","needs_input")]:
            s=self.w.run(q)
            self.assertEqual(s["execution_status"],expected)
            self.assertEqual(s["stats"]["tool_calls"],0)

    def test_history(self):
        s=self.w.run("查询与 Event 58 相似案例")
        self.assertFalse(s["knowledge_evidence"])
        self.assertEqual(s["tool_history"][-1]["tool_name"],"search_historical_cases")

    def test_conversation(self):
        def ask(q):
            return self.w.run(q,session_id="alpha")
        a=ask("帮我分析 Event 58。")
        self.assertEqual(a["model_status"],"review_required")
        self.assertEqual(self.w.run("它为什么需要人工复核？",session_id="beta")["execution_status"],"needs_input")
        b=ask("它为什么需要人工复核？")
        self.assertNotEqual(a["run_id"],b["run_id"])
        self.assertEqual(b["event_id"],"58")
        self.assertEqual(len(b["tool_history"]),2)
        c=ask("哪个传感器异常最明显？")
        self.assertEqual(c["sensor_evidence"]["top_sensors"][0]["feature"],"sensor_140_std")
        d=ask("这个传感器的物理意义是什么？")
        self.assertEqual(d["sensor"],"sensor_140_std")
        self.assertFalse(d["knowledge_evidence"])
        e=ask("再分析一下 Event 36。")
        self.assertEqual(e["event_id"],"36")
        self.assertNotIn("sensor_140",json.dumps(e))
        self.assertEqual(ask("这个传感器的物理意义是什么？")["execution_status"],"needs_input")

    def test_budgets(self):
        for config,reason in [({"max_tool_calls":1},"tool_budget"),({"max_steps":5},"step_budget")]:
            w=Workflow(AgentConfig(log_dir=self.folder,**config))
            s=w.run("请分析 Event 58")
            self.assertEqual(s["stop_reason"],reason)
            self.assertEqual(s["execution_status"],"budget_exhausted")
            self.assertLessEqual(s["current_step"],s["max_steps"])
            self.assertLessEqual(s["stats"]["tool_calls"],w.config.max_tool_calls)
            self.assertTrue(s["final_answer"])

    def test_explicit_clarification_only(self):
        first=self.w.run("它为什么需要人工复核？",session_id="need-event")
        self.assertEqual(first["execution_status"],"needs_input")
        self.assertNotEqual(self.w.run("58",session_id="unrelated")["event_id"],"58")
        second=self.w.run("58",session_id="need-event")
        self.assertEqual(second["intent"],"evidence_conflict")
        self.assertTrue(second["model_conflict"])
        self.assertNotIn("pending_question",second["memory"])

    def test_exact_step_limit(self):
        w=Workflow(AgentConfig(log_dir=self.folder,max_steps=11))
        s=w.run("sensor_140_std 是什么？")
        self.assertEqual(s["current_step"],11)
        self.assertEqual(s["stop_reason"],"completed")
