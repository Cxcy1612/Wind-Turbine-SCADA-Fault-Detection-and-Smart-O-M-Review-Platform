"""真实模型集成测试，缺少本地权重时明确跳过，不自动下载。"""
import json
import unittest

from src.context.context_builder import build_context
from src.evidence.repository import Repository
from src.knowledge.model_files import MODELS, local_dir
from src.retrieval.search import default_engine
from src.retrieval.vector_search import dense_index
from src.tools import search_sensor_knowledge, search_knowledge_base, search_historical_cases


def available(role):
    return all((local_dir(role) / filename).is_file() for filename in MODELS[role][2])


@unittest.skipUnless(available("encoder"), "需要经过校验的本地 BGE-M3 权重")
class LocalModelTests(unittest.TestCase):
    def test_real_vectors(self):
        idx = dense_index(default_engine().repository.chunks)
        self.assertEqual((idx.stats["total"], idx.stats["dimensions"]), (254, 1024))
        for mode in ("bm25", "dense", "hybrid"):
            hits = search_sensor_knowledge("sensor_140_std 是什么？", mode=mode)
            self.assertEqual([h["sensor_id"] for h in hits], ["sensor_140"])
            self.assertEqual(search_knowledge_base("voltage", as_of="2015-01-01T00:00", mode=mode), [])
            self.assertEqual(search_historical_cases("电压", event_id=58, mode=mode), [])
        hits = search_sensor_knowledge("高压电网第二相电压波动意味着什么？", mode="dense")
        self.assertTrue(hits)
        self.assertTrue(all(h["source_type"] == "sensor" and -1 <= h["score"] <= 1 for h in hits))
        print("中文到英文传感器", [h["sensor_id"] for h in hits], flush=True)

    def test_real_hybrid_snapshot(self):
        saved = Repository().index("fusion")
        self.assertEqual(len(saved), 58)
        for key, row in saved.items():
            with self.subTest(event=key):
                ctx = build_context(int(key), "需要核对哪些异常证据？", mode="hybrid")
                self.assertEqual(ctx["event_evidence"]["fusion_result"]["integrated_final_status"],
                                 row["integrated_final_status"])
                self.assertEqual(ctx["event_evidence"]["fusion_result"]["three_source_explanation"],
                                 row["three_source_explanation"])
                self.assertTrue(ctx["knowledge"])
                self.assertTrue(all(h["event_id"] is None for h in ctx["knowledge"]))
                self.assertNotIn("actual_label", json.dumps(ctx, allow_nan=False))

    @unittest.skipUnless(available("reranker"), "需要本地重排权重")
    def test_real_reranker(self):
        ctx = build_context(58, "为什么需要人工复核？", mode="hybrid", rerank=True)
        hits = ctx["knowledge"]
        self.assertEqual([h["rerank_rank"] for h in hits], [1, 2, 3, 4, 5])
        self.assertEqual(ctx["event_evidence"]["fusion_result"]["integrated_final_status"], "review_required")
        self.assertGreater(ctx["retrieval"]["stages"]["reranker"]["ms"], 0)
