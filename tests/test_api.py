"""Miestne rozhranie: ochrana pred cudzími stránkami, úpravy, schvaľovanie, fronta a nastavenia."""
import io
import json
import re
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import requests
from PIL import Image

from helpers import AppTest, LocalServer, picture

from app import config, db, learning, places
from app.config import cfg


class ApiTest(AppTest):
    @classmethod
    def setUpClass(cls):
        super().setUpClass()
        cls.url = cls.enterClassContext(LocalServer()).url
        cls.session = cls.enterClassContext(requests.Session())
        cls.session.trust_env = False

    def setUp(self):
        super().setUp()
        from app import server

        self.server = server
        self.enterContext(patch.object(server.uploader, "state", "idle"))

    def http(self, method, path, **kw):
        return self.session.request(method, self.url + path, timeout=20, **kw)

    def call(self, method, path, body=None, status=200, **kw):
        response = self.http(method, "/api/" + path, json=body, **kw)
        self.assertEqual(response.status_code, status, response.text)
        return response.json()

    def patch(self, pid, status=200, **fields):
        return self.call("PATCH", f"photos/{pid}", fields, status)

    # ---------- prístup ----------
    def test_only_local_application_may_use_it(self):
        pid = self.photo()
        for headers in ({"Host": "evil.example"}, {"Origin": "https://evil.example"}, {"Sec-Fetch-Site": "cross-site"}):
            with self.subTest(headers=headers):
                self.call("PATCH", f"photos/{pid}", {"make": "X"}, 403, headers=headers)
                self.assertEqual(db.get(pid)["make"], "Škoda")
        self.call("GET", "photos", None, 403, headers={"Host": "evil.example"})
        self.call("GET", "photos", None, 403, headers={"Sec-Fetch-Site": "cross-site"})
        self.call("GET", "photos", headers={"Sec-Fetch-Site": "same-origin", "Origin": self.url})
        link = {"Sec-Fetch-Site": "cross-site", "Sec-Fetch-Dest": "document"}
        self.assertEqual(self.http("GET", "/", headers=link).status_code, 200)
        self.assertEqual(self.http("GET", "/", headers=link | {"Sec-Fetch-Dest": "iframe"}).status_code, 403)
        self.call("POST", "shutdown", status=403)

    def test_page_and_options(self):
        page = self.http("GET", "/")
        self.assertEqual((page.status_code, page.headers["cache-control"]), (200, "no-cache"))
        for path in re.findall(r'(?:src|href)="(/[^"]+)"', page.text):
            found = self.http("GET", path)
            self.assertEqual((found.status_code, found.headers["cache-control"]), (200, "no-cache"), path)
            self.assertTrue(found.headers["content-type"].startswith("text/css" if path.endswith("css") else "text/javascript"), path)
        options = self.call("GET", "options")
        self.assertGreater(len(options["countries"]), 100)
        self.assertIn("4:3", options["ratios"])
        self.assertIn("taxicab", options["tags"]["Využitie"])
        self.assertEqual(self.call("GET", "status")["version"], options["version"])

    # ---------- úpravy ----------
    def test_edit_plate_keeps_typed_groups(self):
        pid = self.photo(plate_alt="KK418BN", plate_type="motorcycle")
        row = self.patch(pid, plate="b-ma 1234", plate_country="de")
        self.assertEqual((row["plate"], row["pretty"], row["plate_country"], row["plate_conf"]), ("BMA1234", "B MA 1234", "DE", 1))
        self.assertEqual((row["plate_alt"], row["plate_type"], row["plate_src"]), (None, None, "manual"))
        self.assertEqual(self.patch(pid, plate=None)["level"], "bad")

    def test_invalid_edits_change_nothing(self):
        pid = self.photo()
        before = db.get(pid)
        for fields in ({"lat": 48}, {"lon": 190, "lat": 1}, {"out_path": "x"}, {"upload_status": "done"}, {"review": "ok"}, {"plate": 5},
                       {"plate_country": "Slovensko"}, {"taken_at": "včera"}, {"tags": "taxi"}, {"plate_type": "x"}, {"crop": {"box": [0, 0, 2, 1]}},
                       {"blur": [[0, 0, 5, 1]]}, {"keep_faces": "áno"}, {}):
            with self.subTest(fields=fields):
                self.patch(pid, 400, **fields)
                self.assertEqual(db.get(pid), before)
        self.patch(999, 404, make="X")

    def test_photo_edits(self):
        pid = self.photo(size=(900, 1200), faces=[[.1, .1, .2, .2]])
        row = self.patch(pid, tags=["taxicab", "taxicab"], blur=[[.1, .1, .3, .3]], keep_faces=True, dismissed=["faces"])
        self.assertEqual((row["tags"], row["blur"], row["keep_faces"], row["dismissed"]), (["taxicab"], [[.1, .1, .3, .3]], 1, ["faces"]))
        self.assertEqual(row["final"], [900, 900])
        row = self.call("POST", f"photos/{pid}/crop", {"ratio": "4:3"})
        self.assertEqual((row["final"], row["crop_view"]["mode"]), ([900, 675], "manual"))
        version = row["v"]
        row = self.patch(pid, crop={"box": [0, .25, 1, .8125], "ratio": "4:3"})
        self.assertNotEqual(row["v"], version)
        self.assertEqual(self.patch(pid, crop={"mode": "off"})["level"], "bad")
        self.assertEqual(self.call("POST", f"photos/{pid}/crop", {})["final"], [900, 900])
        self.call("POST", f"photos/{pid}/crop", {"ratio": "2:1"}, 400)

    def test_place_is_completed_from_the_database(self):
        names = [{"city": "Hlohovec", "state": "Trnava", "country_code": "SK", "latitude": 48.43, "longitude": 17.8, "population": 2},
                 {"city": "Hlohovec", "state": "Morava", "country_code": "CZ", "latitude": 48.77, "longitude": 16.76, "population": 1},
                 {"city": "Vienna", "state": "", "country_code": "AT", "latitude": 48.2, "longitude": 16.37, "population": 9}]
        index = [(places._plain(n["city"]), n["population"], n) for n in names]
        places._names.cache_clear()
        self.addCleanup(places._names.cache_clear)
        with patch.object(places, "_index", return_value=index):
            self.assertEqual([p["loc_country"] for p in self.call("GET", "places?q=hlo")], ["SK", "CZ"])
            self.assertEqual(self.call("GET", "places?q=viede")[0]["place"], "Vienna")
            pid = self.photo(place=None, lat=None, lon=None, gps_src=None)
            row = self.patch(pid, place="hlohovec")
            self.assertEqual((row["place"], row["region"], row["lat"], row["gps_src"]), ("Hlohovec", "Trnava", 48.43, "manual"))
            row = self.patch(pid, place="Moja dedina")
            self.assertEqual((row["place"], row["lat"], row["region"], row["gps_src"]), ("Moja dedina", None, None, None))
            # Súradnice z fotoaparátu premenovanie miesta nezmaže.
            self.assertEqual(self.patch(self.photo(), place="Hlohovec")["lat"], 48.377)

    def test_same_place_for_the_whole_day(self):
        first = self.photo(gps_src="manual")
        missing = {"place": None, "lat": None, "lon": None, "gps_src": None}
        same, other_day, sent = self.photo(**missing), self.photo(**missing, taken_at="2026-05-03T10:00:00"), self.photo(**missing, upload_status="done")
        self.assertEqual(self.call("GET", f"photos/{first}/same-day")["count"], 1)
        self.assertEqual(self.call("POST", f"photos/{first}/same-day")["updated"], 1)
        self.assertEqual([db.get(i)["place"] for i in (same, other_day, sent)], ["Trnava", None, None])

    # ---------- schvaľovanie a poradie ----------
    def test_approval_respects_the_rules(self):
        good, marked = self.photo(), self.photo(watermark="Bazoš", plate="BA123AB")
        self.assertEqual(self.call("POST", f"photos/{good}/approve")["upload_status"], "queued")
        self.assertIn("Vodoznak", self.call("POST", f"photos/{marked}/approve", status=409)["detail"])
        self.assertEqual(db.get(marked)["review"], "pending")
        # Vrátenie na kontrolu ju z poradia vyradí.
        self.assertEqual(self.patch(good, review="pending")["upload_status"], "none")
        db.update(good, upload_status="done")
        self.call("POST", f"photos/{good}/approve", status=409)

    def test_approving_many(self):
        sure = self.photo()
        unsure = self.photo("BA123AB", place=None, lat=None, lon=None)
        bad = self.photo("BA124AB", watermark="Bazoš")
        old = self.photo("BA125AB", faces=None)
        result = self.call("POST", "photos/approve", {"filter": {"view": "todo"}, "confident": True})
        self.assertEqual((result["updated"], result["left"]), (1, 3))
        result = self.call("POST", "photos/approve", {"ids": [unsure, bad, old]})
        self.assertEqual((result["updated"], {r["id"] for r in result["reasons"]}), (1, {bad, old}))
        self.assertEqual([db.get(i)["upload_status"] for i in (sure, unsure, bad, old)], ["queued", "queued", "none", "none"])

    def test_bulk_changes_need_a_clear_selection(self):
        ids = [self.photo(name=n) for n in ("a_1.jpg", "a21.jpg", "a31.jpg")]
        for scope in ({"ids": []}, {}, {"filter": {}}, {"ids": [True]}, {"ids": ["1"]}):
            self.call("POST", "photos/bulk", {**scope, "set": {"review": "skip"}}, 400)
        for change in ({"plate": "X"}, {"crop": None}, {}, {"review": "ok"}):
            self.call("POST", "photos/bulk", {"ids": ids, "set": change}, 400)
        self.assertEqual(self.call("POST", "photos/bulk", {"filter": {"view": "all", "q": "a_1"}, "set": {"review": "skip"}})["updated"], 1)
        self.assertEqual([db.get(i)["review"] for i in ids], ["skip", "pending", "pending"])
        db.update(ids[1], upload_status="uploading")
        self.assertEqual(self.call("POST", "photos/bulk", {"ids": ids, "set": {"make": "Audi"}})["updated"], 2)

    def test_queue_modes(self):
        ready, failed, marked = self.photo(review="ok"), self.photo(review="ok", upload_status="failed"), self.photo(review="ok", watermark="Bazoš")
        self.assertEqual(self.call("POST", "upload/enqueue", {"mode": "approved"})["updated"], 1)
        self.assertEqual(self.call("POST", "upload/enqueue", {"mode": "failed"})["updated"], 1)
        self.assertEqual([db.get(i)["upload_status"] for i in (ready, failed, marked)], ["queued", "queued", "none"])
        self.assertEqual(self.call("POST", "upload/enqueue", {"mode": "unqueue"})["updated"], 2)
        self.assertEqual(db.get(ready)["review"], "pending")
        self.call("POST", "upload/enqueue", {"mode": "all"}, 400)

    def test_uncertain_upload_is_resolved_once_and_teaches(self):
        page = {"url": "https://platesmania.com/user1?ok=1", "form": "https://platesmania.com/sk/add", "origin": "https://platesmania.com"}
        pid = self.photo(review="ok", upload_status="check", landing=page)
        self.assertEqual(self.call("POST", "upload/resolve", {"id": pid, "done": True}), {"ok": True, "learned": True})
        self.assertEqual(db.get(pid)["upload_status"], "done")
        self.assertEqual(len(learning.known("success", "https://platesmania.com")), 1)
        for done in (True, False):
            self.call("POST", "upload/resolve", {"id": pid, "done": done}, 409)
        again = self.photo("BA123AB", review="ok", upload_status="check")
        self.call("POST", "upload/resolve", {"id": again, "done": False})
        self.assertEqual(db.get(again)["upload_status"], "queued")
        self.assertEqual([r["status"] for r in self.call("GET", "upload/history")], ["done"])

    def test_start_is_limited_to_waiting_photos(self):
        pid = self.photo()
        self.call("POST", "upload/start", {"only": [pid]}, 409)
        self.call("POST", "upload/neznamy", {}, 400)
        db.update(pid, review="ok", upload_status="queued")
        with patch.object(self.server.uploader, "command", return_value=True) as command:
            self.call("POST", "upload/start", {"only": [pid]})
            self.assertEqual((command.call_args.args, command.call_args.kwargs["only"]), (("start",), [pid]))
            cfg["upload"]["auto_submit"] = True
            self.call("POST", "upload/start", {}, 412)

    def test_removed_photo_leaves_no_trace_and_file_stays(self):
        pid, sent = self.photo(), self.photo(upload_status="done")
        copy = self.photo(dup_kind="exact", dup_of=pid)
        self.assertEqual(self.http("GET", f"/api/photos/{pid}/thumb").status_code, 200)
        db.log_upload(pid, "failed", "x")
        path = Path(db.get(pid)["src_path"])
        self.assertEqual(self.call("POST", "photos/remove", {"ids": [pid, sent]})["removed"], 1)
        self.assertTrue(path.is_file())
        self.assertFalse((cfg.data_dir / "thumbs" / f"{pid}.jpg").exists())
        self.assertIsNone(db.get(copy)["dup_of"])
        self.assertEqual((db.get(pid), self.call("GET", "upload/history")[0]["photo_id"]), (None, None))
        self.assertEqual(db.get(sent)["upload_status"], "done")

    # ---------- zobrazenie ----------
    def test_strip_finds_the_next_photo(self):
        ids = [self.photo() for _ in range(6)]
        self.assertEqual(self.call("GET", f"strip?view=todo&around={ids[3]}&size=3")["index"], 3)
        db.update(ids[3], review="skip")
        found = self.call("GET", f"strip?view=todo&around={ids[3]}&size=3")
        self.assertEqual((found["total"], found["items"][found["index"] - found["start"]]["id"]), (5, ids[4]))
        self.assertEqual(self.call("GET", "strip?view=neznamy")["items"], [])

    def test_images(self):
        pid = self.photo(size=(900, 1200), bbox=[.3, .5, .6, .55])
        size = lambda path: Image.open(io.BytesIO(self.http("GET", f"/api/photos/{pid}/{path}").content)).size  # noqa: E731
        self.assertEqual((size("image"), size("image?edited=true"), size("image?max=300&edited=true")), ((900, 1200), (900, 900), (300, 300)))
        self.assertGreaterEqual(size("plate")[0], 300)
        self.assertEqual(self.http("GET", "/api/photos/99/image").status_code, 404)

    def test_dropped_files_are_kept_apart(self):
        data = picture(self.root / "x.jpg").read_bytes()
        post = lambda name, body: self.http("POST", "/api/inbox", params={"name": name, "modified": 1767225600000}, data=body)  # noqa: E731
        first = post("../../môj výlet.jpg", data).json()["file"]
        self.assertTrue(Path(first).resolve().is_relative_to(cfg.data_dir.resolve() / "inbox"))
        self.assertEqual(Path(first).read_bytes(), data)
        self.assertEqual(post("../../môj výlet.jpg", data).json()["file"], first)
        self.assertNotEqual(post("../../môj výlet.jpg", data + b"1").json()["file"], first)
        self.assertEqual((post("virus.exe", data).status_code, post("a.jpg", b"").status_code), (400, 400))

    # ---------- nastavenia ----------
    def test_settings_are_validated_and_partial(self):
        self.call("PUT", "config", {"jpeg_quality": 86})
        self.assertEqual(json.loads(config.CONFIG_PATH.read_text("utf-8")), cfg.data)
        for bad in ({"upload": {"auto_submit": "false"}}, {"upload": {"success_url_regex": "("}}, {"max_upload_mb": 0}, {"data_dir": "inde"},
                    {"upload": {"auto_submit": True}}, {"home_country": "Slovensko"}, {"automation": {"watch_folder": "/nie/je"}},
                    {"recognition": {"min_plate_conf": 2}}):
            with self.subTest(bad=bad):
                self.call("PUT", "config", bad, 400)
        self.assertEqual((cfg["jpeg_quality"], cfg["upload"]["auto_submit"]), (86, False))
        self.call("PUT", "config", {"upload": {"auto_submit": True, "auto_accepted": "2027-01-01"}})
        self.assertTrue(cfg["upload"]["auto_submit"])

    def test_active_work_protects_settings_and_queue(self):
        pid = self.photo(review="ok", upload_status="queued", upload_error=db.BATCH_MARKER)
        with patch.object(self.server.uploader, "batch_active", return_value=True):
            for method, path, body in [("POST", "upload/enqueue", {"mode": "unqueue"}), ("PATCH", f"photos/{pid}", {"model": "Panda"}),
                                       ("PUT", "config", {"jpeg_quality": 80}), ("POST", "photos/approve", {"ids": [pid]}),
                                       ("POST", "photos/remove", {"ids": [pid]})]:
                with self.subTest(path=path):
                    self.call(method, path, body, 409)
        self.assertEqual(db.get(pid)["upload_status"], "queued")

    def test_pace_can_change_while_uploading(self):
        with patch.object(self.server.uploader, "state", "waiting_rate"):
            self.call("PUT", "config", {"upload": {"min_interval_s": 20, "max_per_hour": 0}})
            self.call("PUT", "config", {"jpeg_quality": 80})
            self.call("PUT", "config", {"upload": {"auto_submit": True, "auto_accepted": "2027-01-01"}}, 409)
            self.call("PUT", "config", cfg.data)  # Uloženie bez zmeny nič nenaruší.
        with patch.object(self.server.uploader, "batch_active", return_value=True):
            self.call("PUT", "config", {"upload": {"max_per_day": 0}})
        self.assertEqual([cfg["upload"][k] for k in ("min_interval_s", "max_per_hour", "max_per_day")], [20, 0, 0])

    def test_folder_overview_and_renaming(self):
        picture(self.root / "Brno" / "a.jpg")
        found = self.call("POST", "folder", {"folder": f' "{self.root / "Brno"}" '})
        self.assertEqual((found["fresh"], found["place"]["place"], found["groups"][0]["name"]), (1, "Brno", "."))
        self.call("POST", "folder", {"folder": str(self.root / "nie je")}, 400)
        self.call("POST", "rename", {"back": "áno"}, 400)
        pid = self.photo(review="ok")
        self.call("POST", "rename")
        deadline = time.monotonic() + 10
        while self.call("GET", "status")["busy"] and time.monotonic() < deadline:
            time.sleep(.02)
        self.assertEqual(Path(db.get(pid)["src_path"]).name, "KK418BH.jpg")

    def test_automatic_folder_needs_consent_and_exact_folder(self):
        for body in ({"ids": [1], "publish": True}, {"folder": ".", "publish": "false"}, {"files": ["a.jpg"], "publish": True}):
            self.call("POST", "automation", {"mode": "local", **body}, 400)
        self.call("POST", "automation", {"mode": "local", "folder": str(self.root), "publish": True}, 403)
        headers = {"Origin": self.url}
        self.call("POST", "automation", {"mode": "local", "folder": str(self.root), "publish": True}, 412, headers=headers)
        cfg["upload"].update(auto_accepted="2027-01-01", base_url="https://platesmania.com.example.net")
        self.call("POST", "automation", {"mode": "local", "folder": str(self.root), "publish": True}, 400, headers=headers)


class StartupTest(AppTest):
    def test_interrupted_work_after_restart(self):
        batch = self.photo(review="ok", upload_status="queued", upload_error=db.BATCH_MARKER)
        waiting, running = self.photo(review="ok", upload_status="queued"), self.photo(review="ok", upload_status="uploading")
        db.init()
        self.assertEqual((db.get(batch)["upload_status"], db.get(batch)["review"]), ("none", "pending"))
        self.assertEqual((db.get(waiting)["upload_status"], db.get(running)["upload_status"]), ("queued", "check"))
        self.assertEqual((db.stats()["held"], db.stats()["attention"], db.stats()["ready"]), (1, 1, 1))

    def test_old_database_is_backed_up_and_upgraded(self):
        import sqlite3
        from contextlib import closing

        db.conn().close()
        path = cfg.data_dir / "photos.db"
        for f in cfg.data_dir.glob("photos.db*"):
            f.unlink()
        with closing(sqlite3.connect(path)) as old:
            old.executescript("""CREATE TABLE photos(id INTEGER PRIMARY KEY, src_path TEXT UNIQUE NOT NULL, file_size INTEGER, mtime REAL, sha256 TEXT,
                phash TEXT, width INTEGER, height INTEGER, taken_at TEXT, date_src TEXT, lat REAL, lon REAL, place TEXT, region TEXT, loc_country TEXT,
                plate TEXT, plate_conf REAL, plate_alt TEXT, plate_country TEXT, country_conf REAL, bbox TEXT, plates_json TEXT, make TEXT, model TEXT,
                car_src TEXT, description TEXT, stage TEXT DEFAULT 'new', review TEXT DEFAULT 'pending', dup_of INTEGER, dup_kind TEXT, out_path TEXT,
                upload_status TEXT DEFAULT 'none', upload_error TEXT, uploaded_at TEXT, upload_url TEXT, note TEXT, error TEXT, updated_at TEXT);
                INSERT INTO photos(src_path, plate, lat, upload_status) VALUES('C:/a.jpg', 'KK418BH', 48.1, 'uploading');""")
        db._local.conn = None
        db.init()
        row = db.get(1)
        self.assertEqual((row["plate"], row["gps_src"], row["upload_status"], row["faces"]), ("KK418BH", "exif", "check", None))
        with closing(sqlite3.connect(cfg.data_dir / "photos-pred-1.1.db")) as backup:
            self.assertEqual(backup.execute("SELECT upload_status FROM photos").fetchone()[0], "uploading")

    def test_settings_of_the_first_version(self):
        config.CONFIG_PATH.write_text(json.dumps({"jpeg_quality": 80, "recognition": {"use_gpu": False, "min_plate_conf": 0.7}, "lmstudio": {"only_missing_make": True},
                                                  "upload": {"auto_submit": True, "max_per_hour": 7}}), encoding="utf-8")
        loaded = config.Config()
        self.assertEqual((loaded["jpeg_quality"], loaded["upload"]["max_per_hour"], loaded["config_version"]), (80, 7, 2))
        self.assertEqual((loaded["recognition"]["use_gpu"], loaded["recognition"]["min_plate_conf"]), (True, .9))
        self.assertFalse(loaded["upload"]["auto_submit"])  # Automatiku treba znova výslovne potvrdiť.
        config.CONFIG_PATH.write_text("{pokazené", encoding="utf-8")
        self.assertEqual(config.Config()["jpeg_quality"], config.DEFAULTS["jpeg_quality"])
        self.assertTrue(config.CONFIG_PATH.with_suffix(".json.bad").is_file())


if __name__ == "__main__":
    unittest.main()
