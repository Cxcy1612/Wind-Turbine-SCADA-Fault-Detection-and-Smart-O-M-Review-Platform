"""验证路由、拒答、隔离、重排预算和评测口径。只用本地模型或可控小样本。"""
import json
from dataclasses import replace
from unittest import TestCase, skipUnless
from unittest.mock import patch
from tempfile import TemporaryDirectory
from pathlib import Path

from evaluate_phase35 import split_stats, aggregate
from make_review_set import generate
from src.paths import PROJECT
from src.knowledge.knowledge_repository import KnowledgeRepository
from src.knowledge.schemas import Document
from src.knowledge.embeddings import VectorCache
from src.knowledge.model_files import local_dir
from src.retrieval.vector_search import DenseIndex
from src.retrieval.evidence_gate import check_knowledge, in_scope
from src.retrieval.inference_cache import InferenceCache
from src.retrieval.hybrid_search import protected_pool, rrf, weighted_rrf
from src.retrieval.router import route, sensor_ids
from src.retrieval.search import SearchEngine
from src.retrieval.terms import dictionary, analyze, compatible
from src.retrieval.reranker import rerank_hits
from src.tools import (get_fusion_result, search_knowledge_base, search_sensor_knowledge,
                       search_historical_cases)
from src.context.context_builder import build_context
from src.evaluation.retrieval import metrics_at_5


class Phase35Tests(TestCase):
    def test_weights(self):
        a,b,c = [dict(chunk_id=i, score=1.) for i in "abc"]
        self.assertEqual(rrf([a,b],[c,b]), weighted_rrf([a,b],[c,b],60,1,1))
        rows = weighted_rrf([a,b],[c,b],30,.5,2.)
        self.assertAlmostEqual(rows[0]["score"], 2.5/32)
        self.assertEqual(rows[1]["chunk_id"], "c")
        for bad in (-1.,0.,float("nan")):
            with self.assertRaises(ValueError):
                weighted_rrf([],[],60,bad,1)

    def test_protect_not_pinning(self):
        docs = [dict(chunk_id=i, score=1., title=i, content=i) for i in "abcdefg"]
        hits = rrf(docs[:-1], [docs[-1], *docs[1:-1]])
        self.assertEqual([h["chunk_id"] for h in protected_pool(hits, 3)], ["b","a","g"])
        self.assertEqual(protected_pool(hits, 3, 0), hits[:3])
        with self.assertRaises(ValueError):
            protected_pool(hits, 1)
        class Rank:
            def score(self, query, passages):
                return [1., 0., -1.]
        self.assertEqual(rerank_hits("q", protected_pool(hits,3), Rank())[0]["chunk_id"], "b")

    def test_routing(self):
        for text, strategy in [("sensor_111_avg", "exact"), ("连续为零", "bm25"),
                               ("如何理解一个测点温度曲线的长周期变化", "dense"),
                               ("RMS voltage", "hybrid"), ("综合分析告警", "hybrid_rerank"),
                               ("量子隧穿效应", "abstain")]:
            self.assertEqual(route(text).selected_strategy, strategy)
        self.assertEqual(route("综合分析告警", allow_rerank=False).selected_strategy, "hybrid")
        self.assertEqual(route("风机历史故障案例").query_type, "historical")
        self.assertEqual(route("风机维修扭矩").query_type, "insufficient")
        self.assertFalse(sensor_ids("xsensor_140_std sensor_140_bad"))

    def test_terms(self):
        self.assertEqual(len(dictionary()), 238)
        for q, expected in [("高压电网第二相电压波动","sensor_140"), ("phase 1 HV grid RMS current","sensor_127"),
                            ("高压电网无功功率","reactive_power_122"), ("active power HV grid","power_6"),
                            ("机舱电压","sensor_218"),("发电机冷却水入口温度1","sensor_228"),
                            ("发电机冷却水出口温度2","sensor_234")]:
            expanded, restrictions = analyze(q)
            self.assertTrue(expanded.startswith(q))
            self.assertEqual([k for k in dictionary() if compatible(k, restrictions)], [expected])
        self.assertNotIn("active power", analyze("reactive power")[1])
        _, inlet = analyze("发电机冷却水入口温度")
        self.assertEqual({k for k in dictionary() if compatible(k, inlet)}, {"sensor_228", "sensor_229"})
        self.assertIn("电压不平衡", analyze("voltage unbalance")[0])

    def test_key_and_partial_pair_reuse(self):
        stats, cache = {}, InferenceCache(5)
        class Rank:
            config = dict(model="m", revision="1")
            def score(self, query, passages):
                return list(map(float,map(len,passages)))
        model = Rank()
        hits = rrf([dict(chunk_id=i, score=1., title=i, content=i) for i in "ab"], [])
        def check(n, query="q"):
            rerank_hits(query, hits, model, cache, stats)
            self.assertEqual(stats["pair"]["misses"], n)
        check(2)
        check(0)
        hits[0]["content"] = "other"
        check(1)
        model.config.update(revision="2")
        check(2)
        check(2, "q2")
        cache.clear()
        check(2)

    def test_audit_gate(self):
        event = dict(event_id="58", asset_id="35", farm_id="C", analysis_window={"start":"2015-10-16T08:40"})
        hit = dict(doc_id="h", chunk_id="h#1", content="历史案例", source_type="historical_case", event_id="11",
                   asset_id="21", farm_id="C", timestamp="2013-01-01T00:00")
        self.assertTrue(in_scope(hit,event))
        for bad in [dict(event_id="058"),dict(asset_id="035"),dict(farm_id="B"),
                    dict(available_at="2017-01-01T00:00"),dict(timestamp="2015-10-16T08:40")]:
            self.assertFalse(in_scope(dict(hit,**bad),event))
        self.assertFalse(in_scope(hit,event, "2015-09-10T00:00"))
        gate = check_knowledge("历史案例",[hit],"historical",set(),event=event)
        self.assertFalse(gate["accepted_evidence"])
        self.assertIn("审核",gate["rejected_evidence"][0]["reason"])

    def test_gate_unrelated_and_asset(self):
        hit = dict(content="轴承", chunk_id="a", source_type="general", dense_score=.1)
        self.assertFalse(check_knowledge("电压", [hit], "simple", {"a"})["accepted_evidence"])
        data = build_context(58,"机组99电压",mode="bm25")
        self.assertFalse(data["evidence_gate"]["accepted_evidence"])

    def test_gate_and_real_fusion(self):
        for event, q, status in [(36,"Event 36 的数据间断能够证明停机吗？","insufficient_evidence"),
                                 (58,"量子隧穿效应是什么？","out_of_domain"),
                                 (58,"sensor_99999_std","insufficient_evidence"),
                                 (58,"齿轮箱维修扭矩是多少","insufficient_evidence")]:
            ctx = build_context(event,q,mode="auto")
            self.assertEqual(ctx["evidence_gate"]["status"],status)
            self.assertEqual(ctx["knowledge"],[])
            self.assertEqual(ctx["event_evidence"]["fusion_result"], get_fusion_result(event)["fusion_result"])

    def test_auto_tools(self):
        t = {}
        self.assertEqual(search_sensor_knowledge("sensor_140_std 是什么？",mode="auto",trace=t)[0]["sensor_id"],"sensor_140")
        self.assertEqual(t["selected_strategy"], "exact")
        self.assertFalse(t["reranker_enabled"])
        self.assertFalse(search_historical_cases("历史案例",58,mode="auto"))
        self.assertFalse(search_knowledge_base("历史故障案例",mode="auto"))
        self.assertFalse(search_knowledge_base("sensor_140",mode="exact",as_of="2015-01-01T00:00"))
        self.assertFalse(search_knowledge_base("sensor_140 温度",mode="auto"))

    def test_time_filter_cache(self):
        d = Document(doc_id="d", content="电压", source_type="general", source="fixture",
                     scope="time_verified", available_at="2012-01-01T00:00")
        e = SearchEngine(KnowledgeRepository([d,replace(d,doc_id="b",content="电压信号",available_at="2014-01-01T00:00")]))
        class Encoder:
            def encode(self, texts):
                return [[1., 0.] for _ in texts]
        class Rank:
            config = {"version": 1}
            def score(self, query, passages):
                return [1.]*len(passages)
        with TemporaryDirectory() as tmp:
            def index(version):
                return DenseIndex(e.repository.chunks, Encoder(), {"version":version},
                                  VectorCache(Path(tmp)/"tiny.db"))
            with patch("src.retrieval.vector_search.dense_index",return_value=index(1)) as dense, \
                 patch("src.retrieval.reranker.reranker",return_value=Rank()):
                trace = {}
                for year,n in [(2016,2),(2013,1),(2011,0)]:
                    hits = e.search("电压",mode="hybrid_rerank",trace=trace,as_of=f"{year}-01-01T00:00")
                    self.assertEqual(len(hits),n)
                    if year == 2013:
                        self.assertEqual(trace["cache"]["vector"]["hits"],1)
                        self.assertEqual(trace["cache"]["pair"]["hits"],1)
                        self.assertEqual(hits[0]["doc_id"],"d")
                    if year == 2011:
                        self.assertEqual(trace["cache"],{})
                dense.return_value = index(2)
                e.search("电压", mode="dense", trace=trace)
                self.assertEqual(trace["cache"]["vector"]["misses"],1)

    @skipUnless((local_dir("encoder")/"onnx/model_quantized.onnx").exists(),"需本地编码器")
    def test_real_automatic_conflict(self):
        ctx = build_context(58,"为什么需要人工复核？",mode="auto",allow_rerank=False)
        self.assertEqual(ctx["evidence_gate"]["status"],"conflicting_evidence")
        self.assertTrue(ctx["evidence_gate"]["requires_human_review"])
        self.assertEqual(ctx["event_evidence"]["fusion_result"],get_fusion_result(58)["fusion_result"])
        self.assertNotIn("review_required",ctx["retrieval"]["rewritten_query"])
        self.assertFalse(ctx["retrieval"]["reranker_enabled"])

    def test_metrics(self):
        self.assertEqual(metrics_at_5(["b","a"],{"a"})["Hit@1"],0)
        data = split_stats(PROJECT/"evaluation")
        self.assertAlmostEqual(data["dev"]["precision_ceiling_positive"],.28)
        self.assertAlmostEqual(data["test"]["precision_ceiling_positive"],.20)
        base = dict(ms=3,proposal_ms=0,trace={"cache":{}},raw_rejected=False,rejected=True)
        m = metrics_at_5([],{"x"})
        r = aggregate([dict(base,id=1,ood=False,candidate_ids=["x"],metrics=m,raw_metrics=m),
                       dict(base,id=2,ood=True,candidate_ids=[],metrics=None,raw_metrics=None)])
        self.assertEqual(r["raw"]["OOD_rejection"],0)
        self.assertEqual(r["gated"]["OOD_rejection"],1)
        self.assertEqual(r["gated"]["false_rejection"],1)

    def test_review(self):
        rows = json.loads((PROJECT/"evaluation/review_phase35.json").read_text(encoding="utf8"))
        self.assertEqual(rows,generate())
        self.assertGreaterEqual(len({r["query"] for r in rows}),100)
        self.assertEqual(len({r["query_type"] for r in rows}),8)
        groups = {}
        for r in rows:
            self.assertEqual(r["review_status"],"pending")
            self.assertFalse(r["reviewed_relevant_doc_ids"] or r["relevance_grade"])
            self.assertEqual(groups.setdefault(r["group_id"],r["split"]),r["split"])
