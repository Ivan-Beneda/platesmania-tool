"""Regresné testy bez prístupu k živej databáze, fotkám či LM Studiu."""

import copy
import csv
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from app import db, duplicates, exporter, lmstudio, recognize, scanner
from app.config import DEFAULTS, cfg
from app.jobs import Cancelled, Job


class ProcessingTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(cfg, "data", copy.deepcopy(DEFAULTS)))
        cfg.data["data_dir"] = str(self.root)
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        self.addCleanup(connection.close)
        self.enterContext(patch.object(db, "conn", return_value=connection))
        db.init()
        self.source = self.root / "zdroj.jpg"
        Image.new("RGB", (240, 160), "red").save(self.source)
        scanner.scan(Job("scan"), str(self.root))
        db.update(1, stage="analyzed", plate="BA123AB", plate_country="SK", lat=0.0)

    def test_scan_skips_partial_gps_and_retries_failed_reads(self):
        broken = self.root / "chybná.png"
        broken.write_bytes(b"bad")
        scanner.scan(Job("scan"), str(self.root))
        self.assertEqual(db.get(2)["stage"], "error")
        self.assertIsNone(db.get(1)["place"])
        Image.new("RGB", (200, 200)).save(broken)
        scanner.scan(Job("scan"), str(self.root))
        self.assertEqual(db.get(2)["stage"], "scanned")
        self.assertEqual(db.stats()["total"], 2)

    def test_duplicate_detection(self):
        db.update(1, review="skip")
        for idx, country in enumerate(["SK", "CZ", "SK"], start=2):
            db.x("INSERT INTO photos(src_path) VALUES (?)", [str(idx)])
            db.update(idx, sha256=db.get(1)["sha256"] if idx == 2 else str(idx),
                      plate="BA123AB", plate_country=country)
        duplicates.find(Job("duplicate"))
        self.assertEqual(db.get(1)["dup_of"], 2)
        self.assertIsNone(db.get(3)["dup_of"])
        self.assertEqual(db.get(4)["dup_kind"], "same_plate")
        cancelled = Job("duplicate")
        cancelled._cancel = True
        with self.assertRaises(Cancelled):
            duplicates.find(cancelled)
        self.assertEqual(db.get(1)["dup_kind"], "exact")

    def test_exports_remain_in_target_and_never_replace_sources(self):
        original = self.source.read_bytes()
        cfg.data.update(filename_pattern="zdroj", subfolder_pattern="..", output_dir=str(self.root))
        db.update(1, out_path=str(self.source))
        exporter.export(Job("export"), overwrite=True)
        dst = Path(db.get(1)["out_path"])
        self.assertNotEqual(dst, self.source)
        self.assertEqual(dst.parent, self.root)
        self.assertEqual(self.source.read_bytes(), original)
        with self.assertRaises(ValueError):
            exporter.make_copy(db.get(1), self.source)
        scanner.scan(Job("scan"), str(self.root))
        self.assertEqual(db.stats()["total"], 1)
        cfg.data.update(filename_pattern="../text/{plate}", output_dir=str(self.root / "nový"))
        exporter.export(Job("export"))
        dst = Path(db.get(1)["out_path"])
        self.assertTrue(dst.is_file())
        self.assertEqual(dst.parent, cfg.output_dir)
        exporter.export(Job("export"))
        report = cfg.output_dir / "export.csv"
        with report.open(encoding="utf-8-sig", newline="") as stream:
            [result] = csv.DictReader(stream, delimiter=";")
        self.assertEqual(result["lat"], "0.0")
        self.assertEqual(result["popis"], dst.with_suffix(".txt").read_text(encoding="utf-8").strip())
        self.assertIn("BA123AB", result["popis"])
        before = report.read_bytes()
        exporter.export(Job("none"), only_approved=True)
        self.assertEqual(report.read_bytes(), before)

    def test_size_error_preserves_previous_export(self):
        exporter.export(Job("export"))
        dst = Path(db.get(1)["out_path"])
        before = dst.read_bytes()
        cfg.data["max_upload_mb"] = 0.0001
        with self.assertRaisesRegex(RuntimeError, "limit"):
            exporter.export(Job("too small"), overwrite=True)
        self.assertEqual(dst.read_bytes(), before)
        cfg.data["max_upload_mb"] = 6
        cfg.data["max_side_px"] = 120
        self.assertTrue(exporter.needs_convert(str(self.source)))
        exporter.export(Job("retry"), overwrite=True)
        self.assertIsNone(db.get(1)["error"])
        self.assertFalse(exporter.needs_convert(str(dst)))
        with Image.open(dst) as image:
            self.assertEqual(image.size, (120, 80))

    def test_lm_fill_respects_review_and_manual_notes(self):
        db.update(1, review="ok", make="Ford", note="Poznámka")
        job = Job("fill")
        response = dict(make="FORD", model="Ka", plate="XYZ", country="PT")
        with patch.object(lmstudio, "check", return_value={"ok": True}), \
                patch.object(lmstudio, "analyze", return_value=response):
            recognize.analyze(job, "lm_missing")
        row = db.get(1)
        self.assertEqual((row["make"], row["model"]), ("Ford", "Ka"))
        self.assertEqual((row["plate_country"], row["plate"], row["plate_alt"]), ("SK", "BA123AB", None))
        db.update(1, model=None)
        with patch.object(lmstudio, "check", return_value={"ok": True}), \
                patch.object(lmstudio, "analyze", side_effect=ValueError("test")):
            recognize.analyze(Job("fill"), "lm_missing")
        self.assertEqual(db.get(1)["note"], "Poznámka")

    def test_lm_empty_models_and_changed_model(self):
        def loaded(key):
            return [{"type": "llm", "key": key, "capabilities": {"vision": True}, "loaded_instances": [{"id": key}]}]

        with patch.object(lmstudio, "_catalog", side_effect=[[], loaded("old"), loaded("new")]):
            self.assertFalse(lmstudio.check()["ok"])
            self.assertEqual(lmstudio.check()["model"], "old")
            self.assertEqual(lmstudio._model(), "new")


if __name__ == "__main__":
    unittest.main()
