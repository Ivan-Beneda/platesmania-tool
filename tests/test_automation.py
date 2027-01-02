"""Spracovanie fotiek: výbery, ochrana ručných údajov, zhoda s AI, schválenie istých fotiek a sledovaný priečinok."""
import json
import os
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

from fastapi import HTTPException

from helpers import AppTest, picture

import app
from app import accelerator, db, learning, lmstudio, recognize
from app.config import cfg
from app.jobs import Cancelled, Job
from app.watcher import Watcher

PLACE = (48.377, 17.587)


class Recognition(AppTest):
    """Spracovanie s náhradami modelov. Výsledok čítania určuje test."""

    def setUp(self):
        super().setUp()
        self.enterContext(patch("requests.Session.request", side_effect=AssertionError("Sieť je zakázaná.")))
        self.vehicle = Mock()
        self.vehicle.status.return_value = {"ready": True}
        self.car = self.vehicle.predict
        self.car.return_value = {"make": "Škoda", "model": "Fabia", "confidence": .96}
        from app import automation, server

        self.enterContext(patch.object(app, "vehicle", self.vehicle, create=True))
        self.automation, self.server = automation, server
        self.enterContext(patch.object(server.uploader, "state", "idle"))
        self.command = self.enterContext(patch.object(server.uploader, "command", side_effect=AssertionError("Nahrávanie.")))
        self.job = Job("automation")
        self.enterContext(patch.object(server.jobs, "current", self.job))
        self.job.state = "done"
        self.start = self.enterContext(patch.object(server.jobs, "start", side_effect=self._start))
        self.enterContext(patch.object(accelerator, "worker_count", return_value=2))
        self.enterContext(patch.object(recognize, "device_info", return_value={"workers": 2}))
        self.alpr = self.enterContext(patch.object(recognize, "get_alpr"))
        self.plate = {"text": "BA123AB", "conf": .97, "region": "Slovakia", "region_conf": .95, "det_conf": .90,
                      "bbox": [.3, .5, .6, .6], "area": 3000}
        self.detect = self.enterContext(patch.object(recognize, "detect_plates", side_effect=lambda *_, **__: [self.plate]))
        self.setup_ai = self.enterContext(patch.object(lmstudio, "setup", return_value={"ready": True, "model": "test"}))
        self.ai = self.enterContext(patch.object(lmstudio, "analyze", return_value={
            "plate": "BA123AB", "country": "SK", "region": "", "make": "Škoda", "model": "Fabia", "confidence": .95}))

    def _start(self, name, fn, *args, **kwargs):
        self.assertIs(fn, self.automation.run)
        self.job.result, self.job._cancel = {}, False
        fn(self.job, *args, **kwargs)
        return True

    def image(self, name="výlet/fotka č. 1.jpg", **kw):
        return str(picture(self.root / name, seed=40 + len(list(self.root.rglob("*.jpg"))), **{"gps": PLACE, **kw}))

    def new(self, **fields):
        """Načítaná, ešte nerozpoznaná fotka."""
        empty = dict.fromkeys(("plate_conf", "country_conf", "plate_rows", "faces", "watermark"))
        return super().photo("", None, None, None, **{**empty, "stage": "scanned", **fields})

    def run_ids(self, *ids, mode="local", **more):
        self.server.automate({"mode": mode, "ids": list(ids), **more})


class AutomationTest(Recognition):
    # ---------- výber ----------
    def test_new_files_are_read_and_sure_ones_prepared(self):
        cfg["lmstudio"]["enabled"] = True  # Režim určuje požiadavka, nie prepínač.
        path = self.image()
        before = Path(path).read_bytes()
        self.server.automate({"mode": "local", "files": [path, path]})
        self.assertEqual(Path(path).read_bytes(), before)
        row = db.get(1)
        self.assertEqual((row["plate"], row["plate_country"], row["make"], row["model"], row["car_src"]), ("BA123AB", "SK", "Škoda", "Fabia", "local"))
        self.assertEqual((row["review"], row["upload_status"], row["camera"], row["faces"]), ("ok", "queued", "Samsung|S23", "[]"))
        self.assertTrue(row["place"])
        self.assertIn("pripravené na nahratie 1", self.job.message)
        self.alpr.assert_called_once_with(use_gpu=True)
        self.ai.assert_not_called()
        self.command.assert_not_called()
        # Znova pridaná fotka sa nečíta druhýkrát.
        self.server.automate({"mode": "local", "files": [path]})
        self.assertEqual((self.job.result["processed"], self.job.result["first"]), (0, 1))

    def test_unsure_photo_waits_for_the_user(self):
        cases = [({"conf": .8}, {}), ({"region_conf": .2, "region": "Spain"}, {}), ({}, {"confidence": .7}), ({}, {"model": ""}), ({"text": "ZVL4IAM"}, {})]
        sure = self.car.return_value
        for plate, car in cases:
            with self.subTest(plate=plate, car=car), patch.dict(self.plate, plate):
                self.car.return_value = sure | car
                self.server.automate({"mode": "local", "files": [self.image(f"a{len(db.q('SELECT id FROM photos'))}.jpg")]})
                self.assertEqual(self.job.result["approved"], 0)
        self.car.return_value = sure
        cfg["automation"]["auto_approve"] = False
        db.x("DELETE FROM photos")
        self.server.automate({"mode": "local", "files": [self.image("istá.jpg")]})
        self.assertEqual(db.q1("SELECT review FROM photos")["review"], "pending")

    def test_folder_without_subfolders(self):
        other = self.new()
        self.image("výlet/auto.jpg")
        self.image("výlet/ďalšie/auto.jpg")
        self.server.automate({"mode": "local", "folder": str(self.root / "výlet"), "recursive": False})
        self.assertEqual(db.stats()["total"], 2)
        self.assertEqual(db.get(other)["stage"], "scanned")
        self.assertEqual(self.job.result["first"], 2)

    def test_scopes_skip_finished_photos(self):
        done = [self.photo(**f) for f in ({"review": "ok"}, {"review": "skip", "make": None}, {"upload_status": "done", "make": None},
                                          {"upload_status": "check", "make": None}, {"upload_status": "uploading", "make": None})]
        new, missing = self.new(), self.photo(make=None, model=None, plate_conf=1)
        before = [db.get(i) for i in done]
        self.assertEqual(self.automation.select("new"), [new])
        self.assertEqual(self.automation.select("missing"), [new, missing])
        self.server.automate({"mode": "local", "scope": "missing"})
        self.assertEqual([db.get(i) | {"dup_of": None, "dup_kind": None} for i in done], before)
        self.assertEqual(self.job.result["processed"], 2)
        self.assertEqual(db.get(missing)["make"], "Škoda")
        # Znovu rozpoznaná fotka sa sama neschváli, používateľ ju má práve otvorenú.
        self.assertEqual(db.get(new)["review"], "pending")

    def test_invalid_requests(self):
        for body in ({"mode": "unknown", "ids": [1]}, {}, {"ids": []}, {"ids": [True]}, {"ids": [0]}, {"scope": "x"}, {"scope": "new", "ids": [1]},
                     {"files": []}, {"files": [str(self.root / "missing.jpg")]}, {"folder": ""}, {"folder": self.image()},
                     {"folder": str(self.root), "recursive": "false"}, {"ids": [1], "refresh": "x"}):
            with self.subTest(body=body):
                with self.assertRaises(HTTPException) as exc:
                    self.server.automate({"mode": "local", **body})
                self.assertEqual(exc.exception.status_code, 400)
        self.start.assert_not_called()

    def test_recognition_runs_next_to_uploading_but_not_next_to_a_batch(self):
        pid = self.new()
        for state in ("running", "waiting_user", "waiting_rate", "paused"):
            self.server.uploader.state = state
            self.run_ids(pid)
            with self.assertRaises(HTTPException) as exc:
                self.server._start("x", None, publish=True)
            self.assertEqual(exc.exception.status_code, 409)
        self.assertEqual(self.start.call_count, 4)
        with patch.object(self.server.uploader, "_batch", {"active": True}), self.assertRaises(HTTPException) as exc:
            self.run_ids(pid)
        self.assertEqual(exc.exception.status_code, 409)

    # ---------- ručné údaje ----------
    def test_manual_and_approved_data_survive(self):
        fields = dict(plate="BL555XX", plate_country="AT", review="ok", car_src="manual", make="Fiat", model="Panda", place="Brno", description="Popis")
        approved = self.photo(**fields)
        typed = self.photo("BL555XX", "AT", "Fiat", "Panda", plate_src="manual", plate_conf=1, country_conf=1, car_src="manual")
        self.run_ids(approved, typed, mode="ai", refresh=True)
        for key, value in fields.items():
            self.assertEqual(db.get(approved)[key], value, key)
        row = db.get(typed)
        self.assertEqual((row["plate"], row["plate_country"], row["make"], row["model"]), ("BL555XX", "AT", "Fiat", "Panda"))
        # Rozdielne čítanie sa ponúkne, neprepíše.
        self.assertEqual(row["plate_alt"], "BA123AB")
        self.assertEqual(json.loads(row["car_alt"]), [{"make": "Škoda", "model": "Fabia"}])

    def test_refresh_replaces_only_estimates(self):
        pid = self.photo("KK418BN", "CZ", "Ford", "Focus", car_src="local", plate_conf=.6, country_conf=.5)
        self.run_ids(pid)
        self.assertEqual((db.get(pid)["plate"], db.get(pid)["make"]), ("KK418BN", "Ford"))
        self.run_ids(pid, refresh=True)
        row = db.get(pid)
        self.assertEqual((row["plate"], row["plate_country"], row["make"], row["model"]), ("BA123AB", "SK", "Škoda", "Fabia"))

    def test_second_photo_of_an_approved_car_gets_its_data(self):
        self.photo("BA123AB", make="Audi", model="A6", generation="4th gen (C7), 2011–2018", review="ok", upload_status="done")
        pid = self.new()
        self.run_ids(pid)
        row = db.get(pid)
        self.assertEqual((row["make"], row["model"], row["generation"], row["car_src"]), ("Audi", "A6", "4th gen (C7), 2011–2018", "same"))
        self.assertEqual(json.loads(row["car_alt"]), [{"make": "Škoda", "model": "Fabia"}])
        self.assertEqual(row["dup_kind"], "same_plate")

    def test_file_that_could_not_be_read_is_tried_again(self):
        path = self.root / "pokazená.jpg"
        path.write_bytes(b"x")
        self.server.automate({"mode": "local", "files": [str(path)]})
        pid = db.q1("SELECT id FROM photos")["id"]
        self.assertEqual(db.get(pid)["stage"], "error")
        picture(path, gps=PLACE)
        self.run_ids(pid)
        self.assertEqual((db.get(pid)["stage"], db.get(pid)["plate"]), ("analyzed", "BA123AB"))

    # ---------- AI ----------
    def test_ai_never_overrides_a_different_local_result(self):
        self.ai.return_value = self.ai.return_value | {"model": "Yeti", "confidence": .99}
        self.car.return_value = {"make": "Škoda", "model": "Octavia", "confidence": .67}
        pid = self.new()
        self.run_ids(pid, mode="ai")
        row = db.get(pid)
        self.assertEqual((row["make"], row["model"], row["car_src"]), ("Škoda", "Octavia", "local"))
        self.assertEqual(json.loads(row["car_alt"]), [{"make": "Škoda", "model": "Yeti"}])
        self.assertEqual(self.job.details[pid]["other"], "Škoda Yeti")

    def test_ai_fills_what_is_missing(self):
        self.car.return_value = {"make": "", "model": "", "confidence": 0, "alternatives": []}
        self.detect.side_effect = lambda *_, **__: []
        pid = self.new()
        self.run_ids(pid, mode="ai")
        row = db.get(pid)
        self.assertEqual((row["make"], row["model"], row["car_src"], row["plate"], row["plate_conf"]), ("Škoda", "Fabia", "lm", "BA123AB", .5))
        self.ai.return_value = self.ai.return_value | {"confidence": .6}
        pid = self.new()
        self.run_ids(pid, mode="ai")
        self.assertIsNone(db.get(pid)["make"])  # Neistý odhad sa nepoužije.

    def test_shorter_ai_model_name_keeps_the_specific_vehicle(self):
        self.car.return_value = {"make": "Ford", "model": "Mustang Mach-E", "confidence": .96}
        self.ai.return_value = self.ai.return_value | {"make": "Ford", "model": "Mustang", "confidence": .98}
        pid = self.new()
        self.run_ids(pid, mode="ai")
        self.assertEqual(db.get(pid)["model"], "Mustang Mach-E")
        self.assertTrue(self.job.details[pid]["shorter"])

    def test_ai_reports_different_country(self):
        self.ai.return_value = self.ai.return_value | {"country": "CZ"}
        pid = self.new()
        self.run_ids(pid, mode="ai")
        self.assertEqual((db.get(pid)["plate_country"], self.server.photo(pid)["country_alt"]), ("SK", "CZ"))

    def test_processing_continues_without_ai(self):
        self.setup_ai.return_value = {"ready": False, "error": "Offline"}
        self.run_ids(self.new(), mode="ai")
        self.assertTrue(self.job.result["warnings"])
        self.assertEqual(db.get(1)["model"], "Fabia")
        cfg["lmstudio"]["url"] = "https://example.invalid/v1"
        self.setup_ai.reset_mock()
        self.run_ids(self.new(), mode="ai")
        self.setup_ai.assert_not_called()
        self.ai.assert_not_called()

    def test_three_failures_stop_ai_only(self):
        self.ai.side_effect = RuntimeError("Odpojené")
        self.run_ids(*[self.new() for _ in range(5)], mode="ai")
        self.assertEqual((self.ai.call_count, self.job.result["processed"], self.job.result["cars"], self.job.result["ai"]), (3, 5, 5, 0))

    def test_unavailable_vehicle_model_still_reads_plate(self):
        self.vehicle.status.return_value = {"ready": False}
        self.run_ids(self.new())
        self.assertEqual(self.job.result["plates"], 1)
        self.assertTrue(self.job.result["warnings"])
        self.car.assert_not_called()

    # ---------- priebeh ----------
    def test_finished_photos_can_be_edited_while_others_wait(self):
        first, second = self.new(), self.new()
        seen = {}

        def detect(*_, **__):
            if second in self.job.pending and first not in self.job.pending:
                seen["edited"] = self.server.patch_photo(first, {"make": "Audi"})["make"]
                with self.assertRaises(HTTPException):
                    self.server.patch_photo(second, {"make": "Audi"})
                # Hromadná zmena vynechá fotku, ktorá ešte čaká. Miesto rozpoznávanie nemení, to dostanú obe.
                seen["model"] = self.server.bulk({"ids": [first, second], "set": {"model": "A4"}})
                seen["place"] = self.server.bulk({"ids": [first, second], "set": {"place": "Trnava"}})["updated"]
                seen["removed"] = self.server.remove({"ids": [second]})["removed"]
            return [self.plate]
        self.detect.side_effect = detect
        self.job.state = "running"
        self.run_ids(first, second)
        self.assertEqual(seen, {"edited": "Audi", "model": {"updated": 1, "waiting": 1}, "place": 2, "removed": 0})
        a, b = db.get(first), db.get(second)
        self.assertEqual((a["make"], a["model"], a["loc_country"], b["make"], b["model"], b["place"], self.job.pending),
                         ("Audi", "A4", "SK", "Škoda", "Fabia", "Trnava", set()))

    def test_cancel_before_write(self):
        def stop(*_, **__):
            self.job._cancel = True
            return []
        self.detect.side_effect = stop
        pid = self.new()
        before = db.get(pid)
        with self.assertRaises(Cancelled):
            self.run_ids(pid)
        self.assertEqual(db.get(pid), before)

    # ---------- automatické nahratie priečinka ----------
    def test_rejected_batch_returns_approval_to_pending(self):
        self.image()
        self.command.side_effect = None
        self.command.return_value = False
        with self.assertRaisesRegex(RuntimeError, "Nahrávanie sa nespustilo"):
            self.automation.run(self.job, "local", folder=str(self.root), publish=True)
        self.assertEqual(self.command.call_args.args, ("batch",))
        self.assertEqual((db.get(1)["review"], db.get(1)["upload_status"]), ("pending", "none"))
        self.assertEqual((self.job.result["review"], db.stats()["held"]), (1, 1))

    def test_missing_second_opinion_never_publishes(self):
        self.image()
        self.setup_ai.return_value = {"ready": False, "error": "Offline"}
        self.automation.run(self.job, "ai", folder=str(self.root), publish=True)
        self.assertEqual((self.job.result["approved"], db.stats()["held"]), (0, 1))
        self.assertIn("AI", db.get(1)["upload_error"])
        self.command.assert_not_called()

    def test_first_photo_of_a_new_country_is_sent_by_the_user(self):
        self.plate.update(text="WA12345", region="Poland")
        self.server.automate({"mode": "local", "files": [self.image("pl1.jpg")]})
        self.assertEqual(self.job.result["approved"], 0)
        learning.remember("trusted", "PL", "ok")
        self.plate.update(text="WA12346")
        self.server.automate({"mode": "local", "files": [self.image("pl2.jpg")]})
        self.assertEqual(self.job.result["approved"], 1)

    def test_internal_folders_are_not_imported(self):
        picture(cfg.data_dir / "thumbs" / "1.jpg")
        picture(cfg.data_dir / "upload_tmp" / "2.jpg")
        self.image("moja.jpg")
        self.server.automate({"mode": "local", "folder": str(self.root)})
        self.assertEqual([Path(r["src_path"]).name for r in db.q("SELECT src_path FROM photos")], ["moja.jpg"])

    def test_moved_file_keeps_its_data(self):
        old = self.image("starý/a.jpg")
        self.server.automate({"mode": "local", "files": [old]})
        db.update(1, upload_status="done", make="Audi")
        new = self.root / "nový" / "b.jpg"
        new.parent.mkdir()
        os.replace(old, new)
        self.server.automate({"mode": "local", "folder": str(new.parent)})
        self.assertEqual(db.stats()["total"], 1)
        self.assertEqual((Path(db.get(1)["src_path"]), db.get(1)["make"], db.get(1)["upload_status"]), (new.resolve(), "Audi", "done"))


class WatcherTest(AppTest):
    def setUp(self):
        super().setUp()
        self.folder = self.root / "Fotoaparát"
        picture(self.folder / "stará.jpg")
        cfg["automation"]["watch_folder"] = str(self.folder)
        self.watcher = Watcher()

    def names(self):
        return [Path(p).name for p in self.watcher.find()]

    def test_only_new_and_complete_files(self):
        self.assertEqual(self.names(), [])
        path = picture(self.folder / "podpriečinok" / "nová.jpg")
        self.assertEqual(self.names(), [])  # Súbor sa ešte môže kopírovať.
        path.write_bytes(path.read_bytes() + b"viac")
        self.assertEqual(self.names(), [])
        self.assertEqual(self.names(), ["nová.jpg"])
        db.x("INSERT INTO photos(src_path) VALUES(?)", (str(path.resolve()),))
        self.assertEqual(self.names(), [])

    def test_files_added_while_closed_and_removed_photos(self):
        self.watcher.find()
        path = picture(self.folder / "medzičasom.jpg")
        self.watcher = Watcher()
        self.names()
        self.assertEqual(self.names(), ["medzičasom.jpg"])
        self.watcher.ignore([str(path.resolve())])  # Používateľ ju odobral z knižnice.
        self.assertEqual(self.names(), [])

    def test_missing_folder_is_reported_and_recovers(self):
        cfg["automation"]["watch_folder"] = str(self.root / "disk")
        self.assertEqual(self.names(), [])
        self.assertIn("nie je dostupný", self.watcher.status()["error"])
        cfg["automation"]["watch_folder"] = ""
        self.assertEqual((self.names(), self.watcher.status()["error"]), ([], ""))


if __name__ == "__main__":
    unittest.main()
