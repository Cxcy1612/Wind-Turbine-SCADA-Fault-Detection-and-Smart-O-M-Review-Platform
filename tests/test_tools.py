"""典型事件与公开工具的契约回归测试。"""
import json
import subprocess
import sys
import unittest
from unittest.mock import patch

from src.evidence.repository import ROOT
from src.evidence.validators import EvidenceError
from src.tools import (get_event_evidence, get_event_metadata, get_offline_prediction,
                       get_streaming_episodes, get_early_warning, get_fusion_result,
                       get_sensor_description, get_sensor_errors)


class ToolTests(unittest.TestCase):
    def test_event_58(self):
        result = get_event_evidence("58")
        self.assertEqual(result["asset_id"], "35")
        self.assertEqual(result["offline_prediction"]["anomaly_vote_fraction"], 0)
        self.assertEqual(result["streaming_detection"]["episodes"], [])
        self.assertEqual(result["streaming_detection"]["full_replay_episode_count"], 122)
        self.assertAlmostEqual(result["early_warning"]["earliest_lead_time_days"], 8.173611, places=5)
        self.assertEqual(result["early_warning"]["total_pre_window_warning_hours"], 6)
        self.assertEqual(result["fusion_result"]["integrated_final_status"], "review_required")
        self.assertEqual(result["fusion_result"]["three_source_relationship"],
                         "temporal_evidence_conflicts_with_offline_normal")

    def test_event_49(self):
        result = get_event_evidence(49)
        self.assertEqual(result["fusion_result"]["integrated_final_status"], "normal")
        self.assertFalse(result["early_warning"]["pre_window_warning_detected"])
        self.assertIsNone(result["early_warning"]["earliest_lead_time_days"])
        self.assertEqual(result["sensor_evidence"]["top_sensors"], [])

    def test_event_55(self):
        result = get_event_evidence(55)
        self.assertEqual(result["fusion_result"]["integrated_final_status"], "anomaly")
        self.assertEqual(result["offline_prediction"]["anomaly_vote_fraction"], 0.7)
        self.assertEqual(len(result["streaming_detection"]["episodes"]), 9)
        self.assertTrue(result["streaming_detection"]["operational_detected"])
        self.assertEqual(result["early_warning"]["episodes"], [])

    def test_individual_tools(self):
        full = get_event_evidence(58)
        for func in (get_event_metadata, get_offline_prediction, get_streaming_episodes,
                     get_early_warning, get_sensor_errors, get_fusion_result):
            part = func("058")
            self.assertEqual(part["event_id"], "58")
            self.assertTrue(part.pop("evidence_source"))
            for key in part:
                self.assertEqual(part[key], full[key])

    def test_sensors(self):
        top = get_sensor_errors(58, 1)["sensor_evidence"]["top_sensors"]
        self.assertEqual(len(top), 1)
        self.assertEqual(top[0]["feature"], "sensor_140_std")
        self.assertEqual(top[0]["supporting_window_count"], 7)
        self.assertAlmostEqual(top[0]["mean_reconstruction_error"], 4.94386784)
        info = get_sensor_description(top[0]["feature"])
        self.assertEqual(info, get_sensor_description("sensor_140"))
        self.assertEqual(info["physical_description"], top[0]["physical_description"])
        self.assertEqual(info["unit"], "V")

    def test_errors(self):
        for key in ("../1", "", None, True, -1):
            self.assertEqual(get_event_evidence(key)["error"]["code"], "invalid_id")
        self.assertEqual(get_event_metadata(999999)["error"]["code"], "event_not_found")
        self.assertEqual(get_sensor_description("unknown")["error"]["code"], "sensor_not_found")
        self.assertEqual(get_sensor_errors(58, -1)["error"]["code"], "invalid_argument")
        with patch("src.evidence.repository.read_csv", side_effect=EvidenceError("file_not_found", "fusion")):
            self.assertEqual(get_fusion_result(58), {"error": {"code": "file_not_found", "field": "fusion"}})

    def test_demo(self):
        for key, code in (("58", 0), ("999999", 1)):
            run = subprocess.run([sys.executable, "-B", str(ROOT / "demo_evidence.py"), "--event-id", key],
                                 cwd=ROOT.parent, capture_output=True, check=False)
            self.assertEqual(run.returncode, code, run.stderr)
            self.assertEqual(json.loads(run.stdout), get_event_evidence(key))
