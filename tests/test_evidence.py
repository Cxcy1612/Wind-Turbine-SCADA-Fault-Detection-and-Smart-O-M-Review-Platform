"""标准库测试。故障注入使用临时目录或内存，原实验目录只读。"""
import json
import tempfile
import unittest
from pathlib import Path

from audit_evidence import audit
from src.evidence.repository import FILES, Repository
from src.evidence.validators import EvidenceError, check_public, number
from src.tools import get_event_evidence


class EvidenceTests(unittest.TestCase):
    def test_full_snapshot_and_protocol(self):
        data = audit()
        self.assertEqual(data["counts"]["checked"], 58)
        self.assertEqual(data["payloads"], 58)
        self.assertEqual(data["episodes"], 4346)
        self.assertEqual(data["counts"]["related_episodes"], 246)
        self.assertEqual(data["counts"]["validation_overlap"], 58)
        self.assertEqual(data["counts"]["training_overlap"], 0)
        self.assertEqual(data["counts"]["with_sensor_ranking"], 36)
        self.assertEqual(data["statuses"], {"review_required": 40, "normal": 1, "anomaly": 17})

    def test_missing_file(self):
        with tempfile.TemporaryDirectory() as tmp:
            with self.assertRaisesRegex(EvidenceError, "file_not_found"):
                Repository(Path(tmp)).event(1)

    def test_corrupt_csv(self):
        cases = [
            ("event_id\n1\n01\n", "duplicate_id"),
            ("id\n1\n", "missing_field"),
            ("event_id\n1\n", "missing_field"),
            ("event_id,event_id\n1,1\n", "invalid_header"),
            ("event_id,x\n1\n", "invalid_data"),
            ("event_id,x\n1,extra,column\n", "invalid_data"),
        ]
        with tempfile.TemporaryDirectory() as tmp:
            path = Path(tmp) / FILES["fusion"]
            path.parent.mkdir(parents=True)
            for text, code in cases:
                with self.subTest(text=text), self.assertRaisesRegex(EvidenceError, code):
                    path.write_text(text, encoding="utf-8-sig")
                    Repository(Path(tmp)).event("1")

    def test_invalid_number(self):
        for value in ("NaN", "inf", "-1", "1.1", "xxx"):
            with self.subTest(value=value), self.assertRaises(EvidenceError):
                number(value, "probability", 1)

    def test_mismatched_sources(self):
        repo = Repository()
        repo.row("offline", 58)["final_status"] = "anomaly"
        with self.assertRaisesRegex(EvidenceError, "source_mismatch"):
            repo.event(58).offline()
        repo.row("convae", 58)["asset_id"] = "9999"
        with self.assertRaisesRegex(EvidenceError, "source_mismatch"):
            repo.event(58).warnings
        repo.episodes["58"].pop()
        with self.assertRaisesRegex(EvidenceError, "source_mismatch"):
            repo.event(58).streaming()

    def test_hidden_fields_never_forwarded(self):
        repo = Repository()
        # 将异常标签、维修结论和额外列替换成标记，验证输出仅提取白名单字段。
        for name in ("convae", "offline", "evaluation", "fusion"):
            repo.row(name, 58).update(label="SECRET", event_description="SECRET",
                                      maintenance_action="SECRET", extra="SECRET",
                                      actual_label="SECRET", prediction_correct="SECRET")
        result = json.dumps(repo.event(58).evidence(), allow_nan=False)
        self.assertNotIn("SECRET", result)
        self.assertNotRegex(result, r"event_\d+_(normal|anomaly)|[A-Z]:\\")
        for value in ({"actual_binary": 0}, {"recorded_diagnosis": "x"},
                      "event_1_normal/file", r"C:\old\data.csv"):
            with self.assertRaisesRegex(EvidenceError, "unsafe_output"):
                check_public({"nested": [value]})

    def test_all_public_results_match_saved_decisions(self):
        repo = Repository()
        for key, row in repo.index("fusion").items():
            with self.subTest(event=key):
                data = get_event_evidence(key)
                self.assertNotIn("error", data)
                self.assertEqual(data["fusion_result"]["integrated_final_status"], row["integrated_final_status"])
                self.assertEqual(data["fusion_result"]["three_source_explanation"], row["three_source_explanation"])
                self.assertEqual(data["event_id"], key)
                text = json.dumps(data, allow_nan=False)
                for forbidden in ("actual_label", "metadata_label", "actual_binary", "prediction_correct",
                                  "event_description", "maintenance_action", "source_file", "pre_exclusion_days"):
                    self.assertNotIn(forbidden, text)
                for path in data["evidence_source"].values():
                    self.assertFalse(Path(path).is_absolute())
                    self.assertEqual(len(list(repo.root.glob(path))), 1)
