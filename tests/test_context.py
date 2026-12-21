import json
from unittest import TestCase

from src.context.context_builder import build_context
from src.evidence.repository import Repository
from src.tools import get_event_evidence


class ContextTests(TestCase):
    def test_real_event_58(self):
        data = build_context(58, "为什么这些电压传感器异常？")
        self.assertEqual(data["event_evidence"], get_event_evidence(58))
        self.assertEqual(len(data["knowledge"]), 5)
        self.assertIn("sensor_140_std", data["keywords"])
        self.assertNotIn("review_required", data["retrieval_query"])
        self.assertIn("C.sensor_140", [r["doc_id"] for r in data["knowledge"]])

    def test_no_ranked_sensors(self):
        for key in (49, 55):
            data = build_context(key)
            self.assertEqual(data["knowledge"], [])
            self.assertEqual(data["keywords"], [])
            self.assertTrue(data["limitations"])
            self.assertTrue(build_context(key, "重构误差")["knowledge"])

    def test_reject_unsafe_or_missing_event(self):
        with self.assertRaises(ValueError):
            build_context(999999)
        with self.assertRaises(ValueError):
            build_context(58, as_of="2015-10-01T00:00")

    def test_all_real_events_and_sources(self):
        repo = Repository()
        ids = repo.index("fusion")
        self.assertEqual(len(ids), 58)
        descriptions = {r["event_description"].strip().lower() for r in repo.index("convae").values()
                        if r["event_description"].strip()}
        with_rank = 0
        for key, row in ids.items():
            with self.subTest(event=key):
                data = build_context(int(key))
                result = data["event_evidence"]
                self.assertEqual(result["fusion_result"]["integrated_final_status"], row["integrated_final_status"])
                self.assertEqual(result["fusion_result"]["three_source_explanation"], row["three_source_explanation"])
                ranked = bool(result["sensor_evidence"]["top_sensors"])
                with_rank += ranked
                self.assertEqual(bool(data["knowledge"]), ranked)
                self.assertEqual(len(data["knowledge_sources"]), len(data["knowledge"]))
                for hit in data["knowledge"]:
                    self.assertTrue(hit["source"] and hit["chunk_id"])
                    self.assertIsNone(hit["event_id"])
                    self.assertIn(hit["source_type"], ("general", "sensor"))
                text = json.dumps(data, ensure_ascii=False, allow_nan=False).lower()
                for forbidden in ("actual_label", "event_label", "event_description", "metadata_label",
                                  "recorded_diagnosis", "maintenance_action", "prediction_correct"):
                    self.assertNotIn(forbidden, text)
                self.assertFalse(any(s in text for s in descriptions))
        self.assertEqual(with_rank, 36)
