"""只在临时目录测试文件输入，不修改知识库或实验输出。"""
import hashlib
import json
from dataclasses import replace
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest import TestCase

from src.knowledge.chunking import split_document
from src.knowledge.knowledge_repository import KnowledgeRepository, approved_documents
from src.knowledge.loaders import load_file, load_cards, load_sensors
from src.evidence.repository import ROOT, Repository


class KnowledgeTests(TestCase):
    def test_real_documents(self):
        repo = KnowledgeRepository()
        restricted = {row["event_description"].strip().casefold()
                      for row in Repository().index("convae").values()
                      if row["event_description"].strip()}
        self.assertEqual(repo.stats(), {"documents": 254, "chunks": 254, "duplicates": 0,
                                        "by_source": {"sensor": 238, "general": 14, "literature_case": 2}})
        dictionary = Repository()
        for doc in load_sensors():
            info = dictionary.describe(doc.sensor_id)
            self.assertEqual(info["physical_description"], doc.title)
            self.assertIn(info["statistics_type"], doc.content)
            self.assertIn(info["unit"], doc.content)
        self.assertEqual(len({c.chunk_id for c in repo.chunks}), 254)
        for c in repo.chunks:
            text = json.dumps(c.as_card(), ensure_ascii=False).casefold()
            self.assertFalse(any(s in text for s in restricted))
            self.assertTrue((ROOT / c.origin).is_file())
            self.assertTrue(c.source)
            self.assertIsNone(c.event_id)
            self.assertIsNone(c.available_at)
            self.assertEqual(c.scope, "retrospective_only")

    def test_raw_boundary_reader(self):
        from audit_phase2_raw import boundaries
        with TemporaryDirectory() as td:
            path = Path(td) / "boundary.csv"
            path.write_bytes(b"time_stamp;asset_id\na;1\nb;1\n")
            self.assertEqual(boundaries(path), (["time_stamp", "asset_id"], ["a", "1"], ["b", "1"]))
            path.write_bytes(b"time_stamp;asset_id\na;1\nb")
            with self.assertRaises(ValueError):
                boundaries(path)

    def test_input_formats(self):
        with TemporaryDirectory() as td:
            row = {"content": "同一段落", "component": "部件", "farm_id": "C"}
            for ext, value in [("txt", row["content"]), ("md", row["content"]),
                               ("json", json.dumps([row])), ("jsonl", json.dumps(row))]:
                path = Path(td) / ("doc." + ext)
                path.write_text(value, encoding="utf-8-sig")
                doc, = load_file(path)
                self.assertEqual(doc.content, row["content"])
                self.assertEqual(doc.source, path.name)
                if ext.startswith("json"):
                    self.assertEqual(doc.component, "部件")

    def test_split_and_duplicate(self):
        doc = replace(load_cards()[0], content="电压变化。" * 80)
        chunks = split_document(doc, max_chars=40, overlap=5)
        self.assertGreater(len(chunks), 1)
        self.assertTrue(all(c.source_url == doc.source_url and len(c.content) <= 40 for c in chunks))
        self.assertEqual(chunks, split_document(doc, 40, 5))
        with self.assertRaises(ValueError):
            split_document(doc, 5, 5)
        with self.assertRaises(ValueError):
            KnowledgeRepository([doc, doc])
        other = replace(doc, doc_id="duplicate", content="  " + doc.content)
        repo = KnowledgeRepository([doc, other])
        self.assertEqual(len(repo.duplicates), 1)
        self.assertEqual(len(repo.documents), 1)

    def test_review_gate(self):
        with TemporaryDirectory() as td:
            base = Path(td)
            (base / "manuals").mkdir()
            path = base / "manuals/fixture.txt"
            path.write_bytes(b"fixture")
            auth = base / "approved.json"
            auth.write_text("{}")
            self.assertEqual(list(approved_documents(base)), [])
            auth.write_text(json.dumps({"manuals/fixture.txt": hashlib.sha256(path.read_bytes()).hexdigest()}))
            self.assertEqual(list(approved_documents(base))[0].source_type, "manual")
            path.write_bytes(b"changed")
            with self.assertRaises(ValueError):
                list(approved_documents(base))
            with self.assertRaises(ValueError):
                load_file(base / "doc.docx", raw=b"")

    def test_label_and_diagnosis_isolation(self):
        with TemporaryDirectory() as td:
            path = Path(td) / "test.json"
            for fields in [{"actual_label": "x"}, {"event_id": "1"}, {"content": "真实标签 x"},
                           {"content": "event_1_normal"}, {"content": "Event 55 故障"},
                           {"scope": "time_verified"}, {"content": "label: abnormal"}]:
                path.write_text(json.dumps({"content": "x", **fields}))
                with self.assertRaises(ValueError):
                    load_file(path)
