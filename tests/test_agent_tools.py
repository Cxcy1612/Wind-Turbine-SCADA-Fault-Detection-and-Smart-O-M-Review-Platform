"""白名单、越权、错误、缓存和无进展测试。桩只用于异常路径，不进入基线指标。"""
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase
from unittest.mock import patch

from src.agent.config import AgentConfig
from src.agent.executor import execute
from src.agent.graph import Workflow
from src.agent.planner import task
from src.agent.state import initial
from src.agent.tool_registry import registry
from src.agent.tracing import read_trace


class AgentToolTests(TestCase):
    def setUp(self):
        tmp = TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.cfg = AgentConfig(log_dir=Path(tmp.name))
        self.specs = registry()

    def call(self, job, state=None):
        state = state or initial("测试",58,"s",self.cfg)
        state["current_task"] = job
        state.update(execute(state,self.specs,self.cfg))
        return state

    def test_definitions(self):
        self.assertEqual(len(self.specs),11)
        for k,spec in self.specs.items():
            self.assertTrue(spec.read_only and callable(spec.handler) and spec.timeout>0)
            self.assertEqual(spec.tool_name,k)
            self.assertEqual(set(spec.required_parameters)|set(spec.optional_parameters),
                             set(spec.input_schema["properties"]))
            self.assertEqual(spec.function_schema()["function"]["name"],k)
            json.dumps(spec.function_schema())

    def test_history_boundary_cannot_be_supplied(self):
        from src.retrieval.search import search_historical_cases, _verified_history
        w=Workflow(self.cfg)
        w.run("Event 58 有没有相似案例？")
        self.assertIsNone(_verified_history.get())
        with self.assertRaises(TypeError):
            search_historical_cases("案例",58,event={"event_id":"58"})

    def test_normalization_and_cache_scope(self):
        s = self.call(task("get_event_metadata",dict(event_id=" 0058 "),""))
        self.assertEqual(s["result"]["data"]["asset_id"],"35")
        self.call(task("get_event_metadata",dict(event_id=58),""),s)
        self.assertEqual((s["stats"]["executions"],s["stats"]["cache_hits"]),(1,1))
        s["run_id"]="new"
        self.call(task("get_event_metadata",dict(event_id="58"),""),s)
        self.assertFalse(s["tool_history"][-1]["cache_hit"])
        s["model_evidence"]={"farm_id":"B"}
        self.call(task("get_event_metadata",dict(event_id=58),""),s)
        self.assertEqual(s["result"]["error"],"scope_mismatch")

    def test_reject_unregistered_and_parameters(self):
        for name,args in [("other",{}),("get_event_metadata",{}),
                          ("get_event_evidence",dict(event_id=36)),
                          ("get_event_evidence",dict(event_id=True)),
                          ("get_sensor_errors",dict(event_id=58,top_k=0)),
                          ("get_sensor_errors",dict(event_id=58,top_k=True)),
                          ("search_knowledge_base",dict(query="test",include_cases=True)),
                          ("search_historical_cases",dict(query="test",event_id=58,event={})),
                          ("get_sensor_description",dict(sensor="../secrets"))]:
            s = self.call(task(name,args,""))
            self.assertIn("error",s["result"])
            self.assertEqual(s["stats"]["executions"],0)

    def test_individual_tools(self):
        for name,key in [("get_offline_prediction","offline_prediction"),
                         ("get_streaming_episodes","streaming_detection"),
                         ("get_early_warning","early_warning"),("get_sensor_errors","sensor_evidence")]:
            self.assertIn(key,self.call(task(name,dict(event_id=58),""))["result"]["data"])

    def test_invalid_output_and_timeout(self):
        name = "get_event_metadata"
        spec = self.specs[name]
        for handler,timeout,code in [(lambda **kw:{},10,"invalid_output"),(spec.handler,0,"tool_timeout")]:
            self.specs[name]=replace(spec,handler=handler,timeout=timeout)
            self.assertEqual(self.call(task(name,dict(event_id=58),""))["result"],dict(error=code))

    def test_exception_is_safe(self):
        def broken(**kwargs):
            raise OSError("private_secret_token")
        w=Workflow(self.cfg)
        name="get_event_evidence"
        w.specs[name]=replace(w.specs[name],handler=broken)
        s=w.run("分析 Event 58")
        self.assertEqual(s["execution_status"],"failed")
        self.assertEqual(s["errors"][0]["code"],"tool_exception")
        self.assertNotIn("private_secret_token",json.dumps(s))
        self.assertEqual(s["stats"]["tool_calls"],1)

    def test_trace_redacted(self):
        w=Workflow(self.cfg)
        s=w.run("齿轮箱维修扭矩是多少 key=secret-value C:/private/data",session_id="hidden-token")
        log=read_trace(self.cfg.log_dir,s["run_id"])
        self.assertEqual(len(log),s["current_step"])
        for secret in ("secret-value","hidden-token","C:/private"):
            self.assertNotIn(secret,json.dumps(log))
        self.assertEqual(log[-1]["node_name"],"finalize")
        with self.assertRaises(ValueError):
            read_trace(self.cfg.log_dir,"../secret")

    def test_no_progress_and_supplement(self):
        def empty(**kwargs):
            kwargs["trace"]["evidence_gate"] = dict(accepted_evidence=[],rejected_evidence=[],
                    reasons=["无可用匹配资料"],knowledge_status="insufficient_evidence")
            return []
        for limit,reason,n in ((0,"supplement_budget",0),(2,"no_progress",1)):
            w=Workflow(replace(self.cfg,max_supplements=limit))
            for name in ("search_knowledge_base","search_sensor_knowledge"):
                w.specs[name]=replace(w.specs[name],handler=empty)
            s=w.run("高压电网第二相电压是什么意思")
            self.assertEqual(s["stop_reason"],reason)
            self.assertEqual(s["stats"]["supplements"],n)
            self.assertEqual(s["stats"]["executions"],1+n)

    def test_duplicate_jobs_in_graph(self):
        def duplicate(s):
            jobs=[task("get_fusion_result",dict(event_id=i),"重复测试") for i in ("058",58)]
            return dict(task_plan=jobs,pending_tasks=jobs)
        with patch("src.agent.planner.plan",duplicate):
            s=Workflow(self.cfg).run("Event 58 概览")
        self.assertEqual(s["stats"]["duplicates"],1)
        self.assertEqual(s["stats"]["executions"],1)
        self.assertEqual(s["model_status"],"review_required")

    def test_rejected_knowledge_cannot_be_cited(self):
        def rejected(**kwargs):
            kwargs["trace"]["evidence_gate"]=dict(accepted_evidence=["bad"],rejected_evidence=[dict(chunk_id="bad")],
                                                 reasons=[],knowledge_status="sufficient")
            return [dict(doc_id="bad",chunk_id="bad",score=1,source="fixture",source_type="general",
                         content="绝不可引用的内容")]
        w=Workflow(self.cfg)
        name="search_knowledge_base"
        w.specs[name]=replace(w.specs[name],handler=rejected)
        s=w.run("连续为零")
        self.assertEqual(s["knowledge_evidence"],[])
        self.assertFalse(s["knowledge_sources"])
        self.assertNotIn("绝不可引用的内容",json.dumps(s,ensure_ascii=False))
