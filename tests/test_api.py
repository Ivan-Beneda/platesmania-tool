"""Kontroly zápisov rozhrania s dočasnou konfiguráciou a databázou v pamäti."""
import copy
import json
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from app import config, db


class ApiTest(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config, "CONFIG_PATH", root / "config.json"))
        self.enterContext(patch.object(config.cfg, "data", copy.deepcopy(config.DEFAULTS)))
        config.cfg.data["data_dir"] = str(root)
        from app import server
        self.server = server
        conn = sqlite3.connect(":memory:")
        conn.row_factory = sqlite3.Row
        self.addCleanup(conn.close)
        self.enterContext(patch.object(db, "conn", return_value=conn))
        db.init()
        for path in ("a_1.jpg", "a21.jpg", "a31.jpg"):
            db.x("""INSERT INTO photos(src_path, stage, plate, plate_country, review)
                    VALUES (?, 'analyzed', 'BA123AB', 'SK', 'ok')""", (path,))

    def test_safeguard_bulk(self):
        for scope in ({"ids": []}, {}, {"filter": {}}):
            with self.assertRaises(HTTPException):
                self.server.bulk({**scope, "set": {"review": "skip"}})
        self.assertEqual(db.stats()["approved"], 3)
        result = self.server.bulk({"filter": {"view": "all", "q": "a_1"}, "set": {"review": "skip"}})
        self.assertEqual(result["updated"], 1)
        self.assertEqual(db.get(1)["review"], "skip")
        for edit in ({"lat": 48}, {"lon": 190, "lat": 1}, {"out_path": "x"}, {"upload_status": "done"}):
            with self.assertRaises(HTTPException):
                self.server.patch_photo(2, edit)

    def test_required_fields_and_review(self):
        db.update(2, plate_country=None)
        db.update(3, review="pending")
        self.assertEqual(self.server.enqueue({"mode": "ids", "ids": [1, 2, 3]})["updated"], 1)
        row = self.server.patch_photo(1, {"plate": None, "taken_at": "2027-01-01T10:15"})
        self.assertFalse(row["plate"])
        self.assertEqual(row["date_src"], "manual")
        self.assertEqual(row["upload_status"], "none")
        self.server.patch_photo(2, {"plate_country": "sk"})
        self.assertEqual(self.server.enqueue({"mode": "approved"})["updated"], 1)
        self.server.bulk({"ids": [2], "set": {"review": "pending"}})
        self.assertEqual(db.stats()["queued"], 0)

    def test_confirm_once(self):
        for i, status in enumerate(["check", "uploading", "done"], 1):
            db.update(i, upload_status=status)
        self.assertEqual(self.server.enqueue({"mode": "ids", "ids": [1, 2, 3]})["updated"], 0)
        self.server.resolve({"id": 1, "done": True})
        for done in (True, False):
            with self.assertRaises(HTTPException):
                self.server.resolve({"id": 1, "done": done})
        self.assertEqual(len(self.server.history(10)), 1)
        self.assertEqual(db.get(1)["upload_status"], "done")

    def test_batch_crash_recovery_does_not_change_manual_queue(self):
        db.update(1, upload_status="queued", upload_error=db.BATCH_MARKER)
        db.update(2, upload_status="queued")
        db.update(3, upload_status="uploading")
        db.init()
        self.assertEqual((db.get(1)["upload_status"], db.get(1)["review"]), ("none", "pending"))
        self.assertEqual(db.stats()["held"], 1)
        self.assertEqual(db.get(2)["upload_status"], "queued")
        self.assertEqual(db.get(3)["upload_status"], "check")
        self.assertEqual([r["id"] for r in self.server.photos(view="held")["rows"]], [1])
        self.server.patch_photo(1, {"review": "ok"})
        self.assertEqual(db.stats()["held"], 0)

    def test_active_batch_protects_queue(self):
        db.update(1, upload_status="queued", upload_error=db.BATCH_MARKER)
        with patch.object(self.server.uploader, "batch_active", return_value=True):
            for fn, args in [(self.server.enqueue, [{"mode": "unqueue"}]),
                             (self.server.patch_photo, [1, {"model": "Panda"}]),
                             (self.server.put_config, [{"upload": {"auto_submit": True}}]),
                             (self.server.approve_confident, [])]:
                with self.assertRaises(HTTPException) as exc:
                    fn(*args)
                self.assertEqual(exc.exception.status_code, 409)
        self.assertEqual(db.get(1)["upload_status"], "queued")

    def test_publish_requires_explicit_folder_and_origin(self):
        for body in [{"ids": [1], "publish": True}, {"folder": ".", "publish": "false"},
                     {"files": ["a.jpg"], "publish": True}, {"incomplete": True, "publish": True},
                     {"folder": ".", "publish": True}]:
            with self.assertRaises(HTTPException):
                self.server.automate({"mode": "local", **body})

    def test_config_preserves_last_valid_settings(self):
        self.server.put_config({"jpeg_quality": 86})
        self.assertEqual(json.loads(config.CONFIG_PATH.read_text("utf-8")), config.cfg.data)
        for bad in ({"upload": {"auto_submit": "false"}}, {"upload": {"success_url_regex": "("}},
                    {"max_upload_mb": 0}, {"data_dir": "elsewhere"}):
            with self.assertRaises(HTTPException):
                self.server.put_config(bad)
        self.assertEqual(config.cfg["jpeg_quality"], 86)
        self.assertFalse(config.cfg["upload"]["auto_submit"])
        self.assertEqual(json.loads(config.CONFIG_PATH.read_text("utf-8")), config.cfg.data)


if __name__ == "__main__":
    unittest.main()
