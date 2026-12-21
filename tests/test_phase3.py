"""离线契约测试。微型向量和桩只验证算法与边界，不用于报告检索性能。"""
import json
import sqlite3
import tempfile
from dataclasses import replace
from pathlib import Path
from unittest import TestCase
from unittest.mock import patch

import numpy as np

from audit_phase2_raw import boundaries, audit_raw
from src.evidence.repository import Repository, read_csv
from src.knowledge.knowledge_repository import KnowledgeRepository
from src.knowledge.schemas import Document
from src.knowledge.embeddings import normalize, VectorCache
from src.paths import AUDIT, FARM_C, PROJECT
from src.retrieval.search import SearchEngine
from src.retrieval.vector_search import NumpyBackend, DenseIndex
from src.retrieval.reranker import rerank_hits
from src.retrieval.hybrid_search import rrf
from src.context.context_builder import build_context
from src.evaluation.retrieval import metrics_at_5, load_dev
from src.tools import search_historical_cases, search_sensor_knowledge, search_knowledge_base


class TinyEncoder:
    def __init__(self):
        self.calls = []

    def encode(self, texts):
        self.calls.extend(texts)
        return [[1., float("a" in t)] for t in texts]


def doc(key):
    return Document(doc_id=key, content="fixture " + key, source="test", source_type="general")


class Phase3Tests(TestCase):
    def test_event58_end(self):
        head, _, last = boundaries(FARM_C / "datasets/58.csv")
        row = next(x for x in read_csv(AUDIT / "event_checks.csv", "audit") if x["event_id"] == "58")
        self.assertEqual(last[head.index("id")], "54432")
        self.assertEqual({last[head.index("time_stamp")], row["raw_data_end"], row["model_data_end"],
                          Repository().row("convae", 58)["data_end"]}, {"2015-10-26 08:40:00"})
        self.assertEqual(audit_raw()["C"]["boundary_check"]["matching_time_bounds"], 58)

    def test_event36_no_inferred_standstill(self):
        context = build_context(36, "间断能证明停机吗？")
        self.assertEqual(context["time_gaps"][0]["missing_grid_steps"], 144)
        self.assertIn("不能证明设备停机", str(context["limitations"]))
        self.assertEqual(context["event_evidence"]["fusion_result"], Repository().event(36).fusion())

    def test_incremental_cache(self):
        encoder = TinyEncoder()
        with tempfile.TemporaryDirectory() as tmp:
            cache = VectorCache(Path(tmp) / "vectors.sqlite3")
            docs = [doc("a"), doc("b")]
            def sync(version=1, length=16):
                return cache.sync(KnowledgeRepository(docs).chunks, encoder, dict(version=version, length=length))
            m = sync()
            np.testing.assert_allclose(np.linalg.norm(m, axis=1), [1, 1], rtol=1e-6)
            docs.reverse()
            np.testing.assert_allclose(m[::-1], sync())
            self.assertEqual(cache.stats["reused"], 2)
            docs[0] = replace(docs[0], component="test")
            sync()
            self.assertEqual(cache.stats["encoded"], 0)
            docs[1] = replace(docs[1], content="new content")
            sync()
            self.assertEqual(cache.stats["encoded"], 1)
            sync(2)
            self.assertEqual(cache.stats["encoded"], 2)
            sync(2, 32)
            self.assertEqual(cache.stats["encoded"], 2)
            docs.pop()
            sync(2, 32)
            db = sqlite3.connect(cache.path)
            try:
                row, = db.execute("SELECT doc_id, metadata FROM vectors WHERE namespace=?",
                                  (cache.stats["namespace"],)).fetchall()
                self.assertEqual(row[0], "b")
                self.assertEqual(json.loads(row[1])["component"], "test")
            finally:
                db.close()

    def test_cosine(self):
        db = NumpyBackend(["a", "b", "c"], [[0, 2], [1, 0], [-1, 0]])
        self.assertEqual(db.search([2, 0], ["a", "b", "c"], 3, 0.1), [("b", 1.)])
        self.assertEqual(db.search([1, 0], ["c", "a"], 1, -1), [("a", 0.)])
        self.assertEqual(db.search([1, 0], [], 5, -1), [])
        for bad in ([[0., 0.]], [[float("nan"), 1.]]):
            with self.assertRaises(ValueError):
                normalize(bad)

    def test_fusion(self):
        a, b = ({"chunk_id": key, "score": score} for key, score in [("a", 100), ("b", 1)])
        hits = rrf([a, b, b], [dict(b, score=0.8)])
        self.assertEqual(len(hits), 2)
        self.assertEqual(hits[0]["chunk_id"], "b")
        self.assertAlmostEqual(hits[0]["rrf_score"], 1/62 + 1/61)
        self.assertEqual(hits[0]["dense_score"], 0.8)
        self.assertEqual(hits[0]["bm25_score"], 1)
        self.assertIsNone(hits[1]["dense_rank"])
        self.assertEqual(rrf([a], [], 1)[0]["score"], 0.5)
        self.assertNotIn("rrf_rank", a)

    def test_rerank(self):
        class Reverse:
            def score(self, query, passages):
                return [0, 1]
        hits = rrf([dict(title=k, content=k, chunk_id=k, score=1) for k in "ab"], [])
        out = rerank_hits("q", hits, Reverse())
        self.assertEqual((out[0]["rrf_rank"], out[0]["rerank_rank"], out[0]["rank_gain"]), (2, 1, 1))
        self.assertGreaterEqual(out[0]["rerank_ms"], 0)
        self.assertEqual(out[0]["rrf_score"], hits[1]["rrf_score"])

    def test_pre_filter(self):
        docs = [doc("a"), replace(doc("b"), scope="time_verified", available_at="2018-01-01T00:00"),
                replace(doc("c"), scope="time_verified", available_at="2030-01-01T00:00")]
        engine = SearchEngine(KnowledgeRepository(docs))
        with tempfile.TemporaryDirectory() as tmp:
            fake = DenseIndex(engine.repository.chunks, TinyEncoder(), {}, VectorCache(Path(tmp)/"x.db"))
            with patch("src.retrieval.vector_search.dense_index", return_value=fake):
                for mode in ("bm25", "dense", "hybrid"):
                    hits = engine.search("fixture", mode=mode, as_of="2020-01-01T00:00")
                    self.assertEqual([h["doc_id"] for h in hits], ["b"])
                self.assertEqual(engine.search("fixture", mode="dense", filters={"farm_id":"A"}), [])

    def test_tools(self):
        self.assertEqual(search_knowledge_base("sensor_140_std 是什么？")[0]["sensor_id"], "sensor_140")
        self.assertEqual(search_sensor_knowledge("sensor_99999", mode="hybrid"), [])
        self.assertEqual(search_historical_cases("voltage", 58, mode="dense"), [])
        with self.assertRaises(ValueError):
            search_knowledge_base("x", mode="invalid")
        with self.assertRaises(ValueError):
            search_knowledge_base("x", mode="bm25", rerank=True)

    def test_metrics(self):
        self.assertIsNone(metrics_at_5([], set()))
        m = metrics_at_5(["x","x","b","c","d","e","a"], {"a","b"})
        self.assertEqual((m["Hit@5"],m["Recall@5"],m["Precision@5"],m["MRR@5"]), (1,0.5,0.2,0.5))
        self.assertAlmostEqual(m["NDCG@5"], (1/np.log2(3))/(1+1/np.log2(3)))
        self.assertEqual(metrics_at_5([], {"x"})["Hit@5"], 0)

    def test_dev_only(self):
        dev = load_dev(PROJECT / "evaluation")
        self.assertEqual(len(dev), 6)
        pending = json.loads((PROJECT/"evaluation/retrieval_pending_review.json").read_text(encoding="utf8"))
        allowed = {d.doc_id for d in KnowledgeRepository().documents}
        self.assertTrue(all(set(s["candidate_ids"]) <= allowed and s["review"] == "pending" for s in pending))
        with tempfile.TemporaryDirectory() as tmp:
            for split in ("dev","test"):
                (Path(tmp)/f"retrieval_{split}.json").write_text('[{"query":"same"}]')
            with self.assertRaises(ValueError):
                load_dev(Path(tmp))
