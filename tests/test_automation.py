"""Lokálna automatizácia, výbery a ochrana manuálnych údajov bez siete a nahrávania."""

import copy
import sqlite3
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException
from PIL import Image

import app
from app import accelerator, config, db, lmstudio, recognize
from app.jobs import Cancelled, Job


class AutomationTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.object(config, "CONFIG_PATH", self.root / "config.json"))
        self.enterContext(patch.object(config.cfg, "data", copy.deepcopy(config.DEFAULTS)))
        config.cfg.data["data_dir"] = str(self.root)
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        self.addCleanup(connection.close)
        self.enterContext(patch.object(db, "conn", return_value=connection))
        db.init()
        self.enterContext(patch("requests.Session.request", side_effect=AssertionError("Sieť je zakázaná.")))
        self.vehicle = Mock()
        self.vehicle.status.return_value = {"ready": True}
        self.vehicle.predict.return_value = {"make": "Ford", "model": "Focus", "confidence": 0.83}
        from app import automation, server
        self.enterContext(patch.object(app, "vehicle", self.vehicle, create=True))
        self.enterContext(patch.object(automation, "vehicle", self.vehicle, create=True))
        self.automation, self.server = automation, server
        self.enterContext(patch.object(server.uploader, "state", "idle"))
        self.enterContext(patch.object(server.uploader, "command", side_effect=AssertionError("Nahrávanie.")))
        self.job = Job("automation")
        self.enterContext(patch.object(server.jobs, "current", self.job))
        self.start = self.enterContext(patch.object(server.jobs, "start", side_effect=self._start))
        self.enterContext(patch.object(accelerator, "worker_count", return_value=2))
        self.enterContext(patch.object(recognize, "device_info", return_value={"workers": 2}))
        self.alpr = self.enterContext(patch.object(recognize, "get_alpr"))
        self.detect = self.enterContext(patch.object(recognize, "detect_plates", return_value=[
            dict(text="BA123AB", conf=0.95, region="Slovakia", region_conf=0.92, det_conf=0.90,
                 bbox=[0.1, 0.2, 0.5, 0.4], area=3000)
        ]))
        self.setup_ai = self.enterContext(patch.object(lmstudio, "setup", return_value={"ready": True, "model": "test"}))
        self.ai = self.enterContext(patch.object(lmstudio, "analyze", return_value={
            "plate": "BA123AB", "country": "SK", "make": "Škoda", "model": "Fabia", "confidence": 0.95
        }))

    def _start(self, name, fn, *args, **kwargs):
        self.assertIs(fn, self.automation.run)
        fn(self.job, *args, **kwargs)
        return True

    def _image(self, name="fotka č. 1.jpg"):
        path = self.root / name
        path.parent.mkdir(parents=True, exist_ok=True)
        Image.new("RGB", (240, 160), "red").save(path)
        return str(path)

    def _row(self, **fields):
        i = db.stats()["total"] + 1
        db.x("INSERT INTO photos(src_path, stage, sha256) VALUES (?, 'scanned', ?)",
             (self._image(f"foto_{i}.jpg"), str(i)))
        if fields:
            db.update(i, **fields)
        return i

    def test_local_files_skips_lm_even_when_enabled(self):
        config.cfg["lmstudio"]["enabled"] = True
        path = self._image()
        self._image("iná.png")
        before = Path(path).read_bytes()
        self.assertEqual(self.server.automate({"mode": "local", "files": [path, path]}), {"ok": True})
        self.assertEqual(Path(path).read_bytes(), before)
        self.assertEqual(db.stats()["total"], 1)
        self.assertEqual(self.job.result["processed"], 1)
        self.assertEqual(self.job.phase, "complete")
        row = db.get(1)
        self.assertEqual((row["plate"], row["plate_country"], row["car_src"]), ("BA123AB", "SK", "local"))
        self.assertEqual((row["make"], row["model"], row["upload_status"]), ("Ford", "Focus", "none"))
        self.assertEqual(self.server.suggestion(1)["local"]["make"], "Ford")
        self.assertEqual(self.server.suggestion(999), {})
        self.alpr.assert_called_once_with(use_gpu=True)
        self.ai.assert_not_called()
        self.setup_ai.assert_not_called()

    def test_nonrecursive_folder_excludes_nested_and_unrelated(self):
        other = self._row()
        self._image("výlet/auto.jpg")
        self._image("výlet/ďalšie/auto.jpg")
        self.server.automate({"mode": "local", "folder": str(self.root / "výlet"), "recursive": False})
        self.assertEqual(db.stats()["total"], 2)
        self.assertEqual(db.get(other)["stage"], "scanned")
        self.assertEqual(self.job.result["first"], 2)
        self.assertEqual(self.server.focus(2)["index"], 1)

    def test_ai_compares_both_and_preserves_manual_review(self):
        fields = dict(stage="analyzed", plate="BL555XX", plate_country="AT", review="ok", car_src="manual",
                      note="Vlastná poznámka", make="Fiat", model="Panda", place="Brno", description="Popis")
        first = self._row(**fields)
        second = self._row()
        self.server.automate({"mode": "ai", "ids": [first, second]})
        for key, value in fields.items():
            self.assertEqual(db.get(first)[key], value, key)
        self.assertEqual(db.get(second)["car_src"], "lm")
        self.assertEqual(db.get(second)["model"], "Fabia")
        self.assertEqual(self.job.result["ai"], 2)
        self.assertEqual(self.job.details[second]["local"]["model"], "Focus")
        self.assertEqual(self.job.details[second]["ai"]["model"], "Fabia")

    def test_uncertain_ai_keeps_local_result(self):
        self.ai.return_value["confidence"] = 0.6
        pid = self._row(stage="analyzed", make="Ford", model="Focus", car_src="local")
        self.server.automate({"mode": "ai", "ids": [pid]})
        row = db.get(pid)
        self.assertEqual((row["make"], row["model"], row["car_src"]), ("Ford", "Focus", "local"))
        self.assertEqual(self.job.details[pid]["ai"]["make"], "Škoda")

    def test_strong_ai_can_upgrade_an_unreviewed_local_estimate(self):
        pid = self._row(stage="analyzed", plate="BA123AB", plate_country="SK",
                        make="Ford", model="Focus", car_src="local")
        self.server.automate({"mode": "ai", "incomplete": True})
        row = db.get(pid)
        self.assertEqual((row["make"], row["model"], row["car_src"]), ("Škoda", "Fabia", "lm"))
        self.assertEqual((row["review"], row["upload_status"]), ("pending", "none"))

    def test_ai_preserves_reviewed_local_estimate_and_manual_pending(self):
        ids = [self._row(stage="analyzed", review=review, make="Ford", model="Focus", car_src=source)
               for review, source in [("ok", "local"), ("pending", "manual")]]
        self.server.automate({"mode": "ai", "ids": ids})
        for pid in ids:
            row = db.get(pid)
            self.assertEqual((row["make"], row["model"]), ("Ford", "Focus"))
            self.assertEqual(self.job.details[pid]["other"], "Škoda Fabia")

    def test_incomplete_ignores_complete_reviewed_skipped_and_uploaded(self):
        self._row(stage="analyzed", review="ok", plate="BA123AB", plate_country="SK",
                  make="Ford", model="Fiesta", car_src="manual")
        self._row(review="skip")
        for status in ("uploading", "check", "done", "skipped"):
            self._row(upload_status=status)
        last = self._row()
        before = [db.get(i) for i in range(1, last)]
        self.server.automate({"mode": "local", "incomplete": True})
        self.assertEqual([db.get(i) for i in range(1, last)], before)
        self.assertEqual(self.job.result["processed"], 1)
        self.assertEqual(self.job.result["first"], last)

    def test_ai_setup_unavailable_continues_local(self):
        self.setup_ai.return_value = {"ready": False, "error": "Offline"}
        self.server.automate({"mode": "ai", "ids": [self._row()]})
        self.assertTrue(self.job.result["warnings"])
        self.assertEqual(db.get(1)["model"], "Focus")
        self.ai.assert_not_called()

    def test_shorter_ai_model_name_keeps_specific_vehicle(self):
        self.vehicle.predict.return_value = {"make": "Ford", "model": "Mustang Mach-E", "confidence": .96}
        self.ai.return_value = {"make": "Ford", "model": "Mustang", "confidence": .98}
        self.server.automate({"mode": "ai", "ids": [self._row()]})
        self.assertEqual(db.get(1)["model"], "Mustang Mach-E")
        self.assertTrue(self.job.details[1]["shorter"])

    def test_ai_rejects_nonlocal_server_before_setup(self):
        config.cfg["lmstudio"]["url"] = "https://example.invalid/v1"
        self.server.automate({"mode": "ai", "ids": [self._row()]})
        self.assertTrue(self.job.result["warnings"])
        self.assertEqual(db.get(1)["model"], "Focus")
        self.setup_ai.assert_not_called()
        self.ai.assert_not_called()

    def test_three_inference_failures_stop_ai_only(self):
        self.ai.side_effect = RuntimeError("Odpojené")
        self.server.automate({"mode": "ai", "ids": [self._row() for _ in range(5)]})
        self.assertEqual(self.ai.call_count, 3)
        self.assertEqual(self.job.result["processed"], 5)
        self.assertEqual(self.job.result["cars"], 5)
        self.assertEqual(self.job.result["ai"], 0)

    def test_unavailable_vehicle_still_reads_plate(self):
        self.vehicle.status.return_value = {"ready": False}
        self.server.automate({"mode": "local", "ids": [self._row()]})
        self.assertEqual(self.job.result["plates"], 1)
        self.assertTrue(self.job.result["warnings"])
        self.vehicle.predict.assert_not_called()

    def test_reject_invalid_scope_and_block_during_upload(self):
        for body in ({"mode": "unknown", "ids": [1]}, {}, {"ids": []}, {"ids": [True]}, {"ids": [0]},
                     {"incomplete": False}, {"incomplete": True, "ids": [1]}, {"files": []},
                     {"files": [str(self.root / "missing.jpg")]}, {"folder": ""}, {"folder": self._image()},
                     {"folder": str(self.root), "recursive": "false"}):
            with self.subTest(body=body):
                with self.assertRaises(HTTPException) as exc:
                    self.server.automate({"mode": "local", **body})
                self.assertEqual(exc.exception.status_code, 400)
                self.start.assert_not_called()
        self.start.reset_mock()
        for state in ("running", "waiting_user", "waiting_rate"):
            self.server.uploader.state = state
            with self.assertRaises(HTTPException) as exc:
                self.server.automate({"mode": "local", "ids": [1]})
            self.assertEqual(exc.exception.status_code, 409)
        self.start.assert_not_called()

    def test_cancel_before_write(self):
        def stop(*args, **kwargs):
            self.job._cancel = True
            return []
        self.detect.side_effect = stop
        pid = self._row()
        before = db.get(pid)
        with self.assertRaises(Cancelled):
            self.server.automate({"mode": "local", "ids": [pid]})
        self.assertEqual(db.get(pid), before)

    def test_rejected_batch_returns_approval_to_pending(self):
        self._image()
        self.vehicle.predict.return_value["confidence"] = .96
        with patch.object(self.server.uploader, "command", return_value=False) as cmd:
            with self.assertRaisesRegex(RuntimeError, "Nahrávanie sa nespustilo"):
                self.automation.run(self.job, "local", folder=str(self.root), publish=True)
            self.assertEqual(cmd.call_args.args, ("batch",))
        self.assertEqual((db.get(1)["review"], db.get(1)["upload_status"]), ("pending", "none"))
        self.assertEqual(self.job.result["review"], 1)
        self.assertEqual(db.stats()["held"], 1)

    def test_ai_fallback_never_publishes_without_second_opinion(self):
        self._image()
        self.vehicle.predict.return_value["confidence"] = .99
        self.setup_ai.return_value = {"ready": False, "error": "Offline"}
        self.automation.run(self.job, "ai", folder=str(self.root), publish=True)
        self.assertEqual(self.job.result["approved"], 0)
        self.assertEqual(db.stats()["held"], 1)
        self.assertIn("AI", db.get(1)["upload_error"])
        self.job.state = "done"
        self.assertEqual(self.server.approve_confident()["updated"], 0)
        self.server.uploader.command.assert_not_called()


if __name__ == "__main__":
    unittest.main()
