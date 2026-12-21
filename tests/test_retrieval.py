"""时间和机组隔离只使用内存占位文本，不为正式库构造历史案例。"""
import json
from dataclasses import replace
from unittest import TestCase

from src.evidence.repository import ROOT
from src.knowledge.knowledge_repository import KnowledgeRepository
from src.knowledge.schemas import Document
from src.retrieval.search import SearchEngine
from src.tools import search_knowledge_base, search_sensor_knowledge, search_historical_cases


class RetrievalTests(TestCase):
    def test_bilingual_and_top_k(self):
        self.assertIn("power.rms", [h["doc_id"] for h in search_knowledge_base("RMS 电压标准差", 3)])
        self.assertEqual(search_knowledge_base("voltage unbalance", 1, filters={"source_type": "general"})[0]["doc_id"],
                         "power.balance")
        self.assertEqual(len(search_sensor_knowledge("电压", 3)), 3)
        self.assertEqual(search_knowledge_base("量子隧穿效应"), [])
        self.assertEqual(search_sensor_knowledge("sensor_99999_std"), [])
        with self.assertRaises(ValueError):
            search_knowledge_base("RMS", 0)
        with self.assertRaises(ValueError):
            search_knowledge_base("RMS", filters={"actual_label": 1})

    def test_exact_and_filter(self):
        for term in ("sensor_140_std", "wind_speed_235_avg", "power_2_max", "reactive_power_119_min"):
            hits = search_sensor_knowledge(term.upper(), filters={"farm_id": "C"})
            self.assertEqual([r["sensor_id"] for r in hits], [term.rsplit("_", 1)[0]])
            self.assertGreater(hits[0]["score"], 0)
            self.assertTrue(hits[0]["source"])
        self.assertEqual(search_sensor_knowledge("sensor_140", filters={"farm_id": "D"}), [])

    def test_cases_opt_in(self):
        self.assertFalse(any(h["source_type"].endswith("case") for h in search_knowledge_base("齿轮油入口压力降低")))
        self.assertEqual(search_knowledge_base("齿轮油入口压力降低", include_cases=True,
                                               filters={"source_type": "literature_case"})[0]["doc_id"], "case.pressure")
        self.assertEqual(search_historical_cases("电压", 58), [])
        with self.assertRaises(ValueError):
            search_historical_cases("电压", 999999)

    def test_time_and_idf_isolation(self):
        cutoff = "2020-01-02T00:00:00"
        self.assertEqual(search_knowledge_base("sensor_140", as_of=cutoff), [])
        d = Document(doc_id="ok", source="test", content="test data", source_type="general",
                     scope="time_verified", available_at="2020-01-01T00:00:00")
        docs = [d, replace(d, doc_id="future", content="test future", available_at="2021-01-01T00:00"),
                replace(d, doc_id="unknown", content="test unknown", scope="retrospective_only", available_at=None),
                replace(d, doc_id="zone", content="test zone", available_at="2019-01-01T00:00Z")]
        hits = SearchEngine(KnowledgeRepository(docs)).search("test", as_of=cutoff)
        self.assertEqual(hits, SearchEngine(KnowledgeRepository([d])).search("test"))
        self.assertEqual(hits[0]["doc_id"], "ok")

    def test_case_boundaries(self):
        meta = {"event_id": "1", "asset_id": "2", "farm_id": "C", "analysis_window": {"start": "2020-01-01T00:00"}}
        d = Document(doc_id="ok", source="fixture", source_type="historical_case", content="test text",
                     farm_id="C", asset_id="3", event_id="4", timestamp="2019-01-01T00:00")
        bad = [{"event_id": "01"}, {"asset_id": "02"}, {"farm_id": "B"},
               {"timestamp": "2020-01-01T00:00"}, {"available_at": "2021-01-01T00:00"}]
        docs = [d] + [replace(d, doc_id=str(i), content="test " + str(i), **changes) for i, changes in enumerate(bad)]
        engine = SearchEngine(KnowledgeRepository(docs))
        self.assertEqual(engine.search("test", include_cases=True), [])
        self.assertEqual([h["doc_id"] for h in engine.search("test", history_for=meta)], ["ok"])
        self.assertEqual(engine.search("test", history_for=meta, as_of="2019-12-31T00:00"), [])

    def test_evaluation_split_integrity(self):
        ids = {d.doc_id for d in KnowledgeRepository().documents}
        questions = set()
        for split in ("dev", "test"):
            samples = json.loads((ROOT / "evaluation" / ("retrieval_" + split + ".json")).read_text(encoding="utf-8"))
            self.assertTrue(samples)
            for sample in samples:
                self.assertNotIn(sample["query"], questions)
                questions.add(sample["query"])
                self.assertLessEqual(set(sample["candidate_ids"]), ids)

    def test_context_scope(self):
        d = Document(doc_id="local", source="fixture", content="test text", source_type="manual",
                     asset_id="2", farm_id="C")
        engine = SearchEngine(KnowledgeRepository([d]))
        self.assertEqual(engine.search("test", asset_id="3", farm_id="C"), [])
        self.assertEqual(engine.search("test", asset_id="2", farm_id="B"), [])
        self.assertEqual(len(engine.search("test", asset_id="2", farm_id="C")), 1)
