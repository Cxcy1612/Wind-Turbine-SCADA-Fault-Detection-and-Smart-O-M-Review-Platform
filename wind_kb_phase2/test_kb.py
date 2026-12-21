"""仅使用临时文件与模拟工具返回值，不需要本地实验输出或网络。"""
import json
import tempfile
import unittest
from pathlib import Path

from .__main__ import run
from .bridge import event_summary
from .check_project import check, ids_from_csv
from .retrieval import KnowledgeIndex, read_cards, search_knowledge_base, tokenize


def fixture(n):
    """虚构的示例编号与测点，只测试接口。"""
    sensors = [] if n == 2 else [{
        "feature": "sensor_9001_std",
        "physical_description": "Phase voltage RMS",
        "mean_reconstruction_error": 1.5, "ground_truth": "discard-me",
    }]
    return {"event_id": str(n), "actual_label": "discard-me",
            "fusion_result": {"integrated_final_status": "review_required"},
            "sensor_evidence": {"top_sensors": sensors}}


class TestKnowledge(unittest.TestCase):
    def test_corpus(self):
        cards = read_cards()
        self.assertEqual(len(cards), 16)
        self.assertEqual(len({r["source_url"] for r in cards}), 6)
        self.assertTrue(all(r["scope"] == "retrospective_only" for r in cards))

    def test_case_opt_in(self):
        self.assertEqual(len(KnowledgeIndex().cards), 14)
        self.assertEqual(search_knowledge_base("齿轮油入口压力降低"), [])
        self.assertEqual(search_knowledge_base("齿轮油入口压力降低", include_cases=True)[0]["doc_id"], "case.pressure")

    def test_voltage(self):
        hits = search_knowledge_base("sensor_140_std 的重构误差最高，能确认三相电压不平衡吗？", 3)
        self.assertEqual(hits[0]["doc_id"], "power.balance")
        self.assertIn("ae.error", [row["doc_id"] for row in hits])
        self.assertTrue(all("section" in r and r["score"] > 0 for r in hits))

    def test_chinese_and_english(self):
        for question, target in [("voltage unbalance","power.balance"),
                                 ("环境温度传感器同时异常","scada.regressor"),
                                 ("C 场连续为零","care.zeros"),
                                 ("RMS 电压标准差","power.rms")]:
            with self.subTest(question=question):
                self.assertEqual(search_knowledge_base(question, 1)[0]["doc_id"], target)

    def test_identifier(self):
        self.assertEqual(tokenize("SENSOR_432_STD"), ["sensor_432_std", "sensor_432", "std"])
        self.assertNotIn("voltage", tokenize("sensor_140_std"))

    def test_unmatched_query(self):
        self.assertEqual(search_knowledge_base("量子隧穿效应"), [])

    def test_invalid_query(self):
        for query, k in [("", 5), ("\n", 1), ("RMS", 0), ("RMS", -1), ("RMS", True)]:
            with self.assertRaises(ValueError):
                search_knowledge_base(query, k)

    def test_unsafe_cards_and_duplicate_ids(self):
        card = read_cards()[0]
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "bad.jsonl"
            for rows in [[card, card],[dict(card, actual_label="x")],[dict(card, scope="live")],
                         [dict(card, source_url="")],[dict(card, kind="event")]]:
                path.write_text("\n".join(json.dumps(r) for r in rows), encoding="utf-8")
                with self.assertRaises(ValueError):
                    read_cards(path)


class TestProjectInterface(unittest.TestCase):
    def test_adapter(self):
        data = run(event_id=1, fetch=fixture)
        self.assertEqual(data["event"]["status"], "review_required")
        self.assertIn("sensor_9001_std", data["query"])
        self.assertNotIn("review_required", data["query"])
        self.assertNotIn("discard-me", json.dumps(data, allow_nan=False))
        self.assertIn("ae.error", [m["doc_id"] for m in data["matches"]])

    def test_no_sensors_no_unsupported_evidence(self):
        data = run(event_id=2, fetch=fixture)
        self.assertEqual(data["matches"], [])
        self.assertEqual(data["event"]["sensors"], [])
        self.assertTrue(run("连续零值", event_id=2, fetch=fixture)["matches"])

    def test_lookup_failures(self):
        for bad in [{"error": {"code": "event_not_found"}}, fixture(3),
                    dict(fixture(1), sensor_evidence={}), dict(fixture(1), fusion_result={})]:
            with self.assertRaises(ValueError):
                event_summary(1, lambda n: bad)

    def test_bad_sensor_values(self):
        for field, value in [("mean_reconstruction_error", float("nan")),
                             ("physical_description", "C:/private/secret"),
                             ("feature", "event_1_normal")]:
            data = fixture(1)
            data["sensor_evidence"]["top_sensors"][0][field] = value
            with self.assertRaises(ValueError):
                event_summary(1, lambda n: data)

    def test_index(self):
        with tempfile.TemporaryDirectory() as td:
            path = Path(td) / "index.csv"
            path.write_text("event_id,private_column\n1,x\n2,y\n", encoding="utf-8-sig")
            ids = ids_from_csv(path)
            self.assertEqual(ids, [1,2])
            report = check(ids, fixture)
            self.assertEqual(report["read_ok"], 2)
            self.assertEqual(report["with_sensor_results"], 1)
            self.assertEqual(report["without_sensor_results"], 1)
            self.assertEqual(report["errors"], 0)
            for bad in ["event_id\n1\n01\n","other_id\n1\n","event_id\nno\n"]:
                path.write_text(bad, encoding="utf-8")
                with self.assertRaises(ValueError):
                    ids_from_csv(path)


if __name__ == "__main__":
    unittest.main()
