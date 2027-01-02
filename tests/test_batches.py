"""Tisíce fotiek naraz: miesto pre celý priečinok alebo deň, názvy podľa ŠPZ, priebežné schvaľovanie a pokračovanie."""
import os
import unittest
from pathlib import Path
from unittest.mock import patch

from fastapi import HTTPException

from helpers import picture
from test_automation import Recognition

from app import db, duplicates, places, renamer
from app.config import cfg
from app.jobs import Cancelled, Job
from app.values import site_text

VIENNA = {"place": "Vienna", "region": "Vienna", "loc_country": "AT", "lat": 48.20849, "lon": 16.37208}
NO_GPS = {"place": None, "loc_country": None, "lat": None, "lon": None, "gps_src": None}


class PlaceTest(Recognition):
    def test_folder_name_suggests_the_place(self):
        for folder, expected in {"2026-05 Viedeň": "Vienna", "Košice 12.6": "Košice", "Nový Jork": "New York City", "Praha-centrum": "Prague",
                                 "San Marino": "San Marino", "100CANON": None, "Moje fotky áut": None, "best of": None, "Nova fotky": None}.items():
            found = places.guess(str(self.root / folder), "SK")
            self.assertEqual(found and found["place"], expected, folder)
        self.assertEqual(places.guess(str(self.root / "San Marino"))["loc_country"], "SM")
        self.assertEqual(places.guess(str(self.root / "Viedeň" / "RAW"), "SK")["place"], "Vienna")

    def test_one_place_for_a_folder_without_gps(self):
        root = self.root / "jún"
        for name in ("a.jpg", "Viedeň/b.jpg", "Viedeň/večer/c.jpg"):
            self.image(f"jún/{name}", gps=None)
        self.image("jún/Viedeň/mobil.jpg")  # Fotka z telefónu má vlastnú polohu.
        info = self.server.folder_info({"folder": str(root)})
        self.assertEqual((info["total"], info["fresh"], info["place"]), (4, 4, None))
        self.assertEqual({g["name"]: (g["count"], g["place"] and g["place"]["place"]) for g in info["groups"]},
                         {".": (1, None), "Viedeň": (2, "Vienna"), os.path.join("Viedeň", "večer"): (1, "Vienna")})
        vienna = next(g for g in info["groups"] if g["name"] == "Viedeň")
        self.server.automate({"mode": "local", "folder": str(root), "places": [
            {"key": info["folder"], "place": "Trnava"}, {"key": vienna["key"], **vienna["place"]}]})
        found = {Path(r["src_path"]).name: r for r in db.q("SELECT * FROM photos")}
        self.assertEqual({n: (r["place"], r["loc_country"], r["gps_src"]) for n, r in found.items()},
                         {"a.jpg": ("Trnava", "SK", "manual"), "b.jpg": ("Vienna", "AT", "manual"), "c.jpg": ("Vienna", "AT", "manual"),
                          "mobil.jpg": (found["mobil.jpg"]["place"], "SK", "exif")})
        self.assertIsNotNone(found["b.jpg"]["lat"])
        self.assertEqual(site_text(found["b.jpg"]), "Vienna, Austria")
        self.assertEqual(self.server.folder_info({"folder": str(root)})["fresh"], 0)

    def test_missing_places_by_day_and_folder(self):
        day = "2026-05-02T10:00:00"
        a, b = (self.photo(f"KK41{i}BH", name=f"DCIM/{i}.jpg", taken_at=day, **NO_GPS) for i in range(2))
        c = self.photo("KK412BH", name="DCIM/2.jpg", taken_at="2026-05-03T09:00:00", **NO_GPS)
        d = self.photo("KK413BH", name="DCIM/3.jpg", date_src="file", **NO_GPS)
        self.photo("KK414BH", name="telefón/1.jpg", taken_at=day)  # Z rovnakého dňa poznáme Trnavu.
        self.photo("KK415BH", name="DCIM/5.jpg", dismissed=["place"], **NO_GPS)
        self.photo("KK416BH", name="DCIM/6.jpg", upload_status="done", **NO_GPS)
        found = self.server.missing_places()
        self.assertEqual((found["by"], found["total"], db.stats()["noplace"]), ("day", 4, 4))
        self.assertEqual({g["key"]: (g["count"], g["place"] and g["place"]["place"]) for g in found["groups"]},
                         {"2026-05-02": (2, "Trnava"), "2026-05-03": (1, None), "": (1, None)})
        self.assertEqual(found["groups"][0]["samples"], [a, b])
        self.assertEqual(self.server.missing_places("folder")["groups"][0]["count"], 4)
        result = self.server.fill_places({"by": "day", "items": [{"key": "2026-05-02", **VIENNA}]})
        self.assertEqual((result["updated"], db.get(a)["place"], db.get(c)["place"]), (2, "Vienna", None))
        folder = str(Path(db.get(c)["src_path"]).parent)
        self.assertEqual(self.server.fill_places({"by": "folder", "items": [{"key": folder, "place": "Autosalón, Nitra"}]})["updated"], 2)
        self.assertEqual((db.get(d)["place"], db.get(d)["lat"], db.get(a)["place"]), ("Autosalón, Nitra", None, "Vienna"))

    def test_folders_are_offered_when_they_say_more(self):
        for folder, day in (("Brno", 1), ("Brno", 2), ("Trnava", 3)):
            self.photo(name=f"{folder}/{day}.jpg", taken_at=f"2026-05-0{day}T10:00:00", **NO_GPS)
        found = self.server.missing_places()
        self.assertEqual(found["by"], "folder")
        self.assertEqual([(Path(g["key"]).name, g["count"], g["place"]["place"]) for g in found["groups"]], [("Brno", 2, "Brno"), ("Trnava", 1, "Trnava")])

    def test_invalid_places_are_refused(self):
        for body in ({}, {"by": "day"}, {"by": "x", "items": [{"key": "a", "place": "Trnava"}]}, {"by": "day", "items": [{"key": "a"}]},
                     {"by": "day", "items": [{"key": "a", "place": "X", "lat": 100, "lon": 1}]}, {"by": "day", "items": [{"place": "X"}]}):
            with self.subTest(body=body), self.assertRaises(HTTPException) as exc:
                self.server.fill_places(body)
            self.assertEqual(exc.exception.status_code, 400)


class DescriptionTest(Recognition):
    def test_text_for_the_site(self):
        row = {"place": "Trnava", "region": "Trnava Region", "loc_country": "SK"}
        place = "Trnava, Trnava Region, Slovakia"
        for text, expected in ((None, place), ("Limitovaná edícia", f"Limitovaná edícia. {place}"), ("Pekný kus!", f"Pekný kus! {place}"),
                               ("Trnava, Slovensko", "Trnava, Slovensko")):
            self.assertEqual(site_text(row | {"description": text}), expected)
        self.assertEqual(site_text({"description": "Bez miesta"}), "Bez miesta")
        cfg["upload"]["place_in_description"] = False
        self.assertEqual(site_text(row), "")
        next(f for f in cfg["upload"]["fields"] if f["key"] == "comment")["value"] = "{make} {model}"
        self.assertEqual(site_text(row | {"make": "Audi", "model": "A4"}), "Audi A4")

    def test_description_for_many_photos(self):
        ids = [self.photo(f"KK41{i}BH") for i in range(3)]
        self.server.bulk({"ids": ids[:2], "set": {"description": "Zraz Trnava 2026"}})
        self.assertEqual([self.server.photo(i)["details"] for i in ids], ["Zraz Trnava 2026", "Zraz Trnava 2026", "Trnava, Slovakia"])


class RenameTest(Recognition):
    def rename(self, back=False):
        job = Job("názvy")
        renamer.run(job, back)
        return job.message

    def names(self):
        return [Path(r["src_path"]).name for r in db.q("SELECT src_path FROM photos ORDER BY id")]

    def test_files_are_named_by_plate_and_back(self):
        a = self.photo("1AB0234", "CZ", name="DSC 1.jpg", review="ok")
        b = self.photo("1AB0234", "CZ", name="DSC 2.jpg", review="ok", upload_status="done")
        self.photo("KK419BH", name="DSC 3.jpg")  # Neschválená ŠPZ nemusí byť správna.
        other = picture(self.root / "1AB0234-2.jpg")  # Cudzí súbor s rovnakým názvom sa neprepíše.
        before = [Path(db.get(i)["src_path"]).read_bytes() for i in (a, b)] + [other.read_bytes()]
        self.assertEqual(self.rename(), "Premenované súbory: 2.")
        self.assertEqual(self.names(), ["1AB0234.jpg", "1AB0234-3.jpg", "DSC 3.jpg"])
        self.assertEqual([Path(db.get(i)["src_path"]).read_bytes() for i in (a, b)] + [other.read_bytes()], before)
        self.assertEqual((db.stats()["renamed"], self.rename()), (2, "Premenované súbory: 0."))
        db.update(a, plate="1AB0235")
        self.rename()
        self.assertEqual(self.names()[0], "1AB0235.jpg")
        self.assertEqual(self.rename(back=True), "Vrátené názvy: 2.")
        self.assertEqual((self.names(), db.stats()["renamed"]), (["DSC 1.jpg", "DSC 2.jpg", "DSC 3.jpg"], 0))

    def test_missing_file_does_not_stop_the_rest(self):
        a, b = self.photo("KK418BH", review="ok"), self.photo("KK419BH", review="ok")
        Path(db.get(a)["src_path"]).unlink()
        self.assertIn("Nepodarilo sa: 1", self.rename())
        self.assertEqual(Path(db.get(b)["src_path"]).name, "KK419BH.jpg")

    def test_busy_file_keeps_its_name(self):
        cfg["automation"]["rename_files"] = True
        pid = self.photo("KK418BH")
        with patch.object(Path, "rename", side_effect=PermissionError("otvorený")), patch.object(renamer.time, "sleep"):
            self.server.approve(pid)
        self.assertEqual((db.get(pid)["review"], db.get(pid)["orig_name"]), ("ok", None))

    def test_renaming_after_approval_is_optional(self):
        a, b = self.photo("KK418BH", name="a.jpg"), self.photo("KK419BH", name="b.jpg")
        self.server.approve(a)
        cfg["automation"]["rename_files"] = True
        self.server.approve_many({"ids": [b]})
        self.assertEqual(self.names(), ["a.jpg", "KK419BH.jpg"])
        self.assertEqual(db.get(b)["orig_name"], "b.jpg")
        self.server.automate({"mode": "local", "files": [self.image("c.jpg")]})
        self.assertEqual(self.names()[2], "BA123AB.jpg")


class LongRunTest(Recognition):
    def files(self, n):
        return [self.image(f"dlhá/{i:03}.jpg") for i in range(n)]

    def test_sure_photos_are_ready_before_the_run_ends(self):
        seen, number = [], iter(range(100, 1000))

        def detect(*_, **__):
            seen.append(db.stats()["ready"])
            return [self.plate | {"text": f"BA{next(number)}AB"}]
        self.detect.side_effect = detect
        self.server.automate({"mode": "local", "files": self.files(45)})
        self.assertEqual((seen[39], seen[44]), (0, 40))
        self.assertEqual((db.stats()["ready"], self.job.result["approved"]), (45, 45))
        self.assertIn("pripravené na nahratie 45", self.job.message)

    def test_stopping_keeps_finished_work_and_the_rest_can_continue(self):
        number = iter(range(100, 1000))

        def detect(*_, **__):
            n = next(number)
            self.job._cancel = n == 102
            return [self.plate | {"text": f"BA{n}AB"}]
        self.detect.side_effect = detect
        with self.assertRaises(Cancelled):
            self.server.automate({"mode": "local", "files": self.files(5)})
        stats = db.stats()
        self.assertEqual((stats["ready"], stats["unread"]), (2, 3))
        self.server.automate({"mode": "local", "scope": "new"})
        self.assertEqual((db.stats()["ready"], db.stats()["unread"]), (5, 0))

    def test_interrupted_reading_of_files_continues(self):
        paths = self.files(3)
        for path in paths:
            db.x("INSERT INTO photos(src_path, stage) VALUES(?, 'new')", (str(Path(path).resolve()),))
        self.assertEqual((db.stats()["unread"], db.stats()["todo"]), (3, 0))
        self.server.automate({"mode": "local", "scope": "new"})
        self.assertEqual((db.stats()["analyzed"], self.job.result["processed"]), (3, 3))

    def test_photo_taken_by_the_uploader_is_left_alone(self):
        first, second = self.new(), self.new()

        def detect(*_, **__):
            db.update(second, upload_status="uploading", make="Audi")
            return [self.plate]
        self.detect.side_effect = detect
        self.run_ids(first, second, refresh=True)
        self.assertEqual((db.get(second)["make"], db.get(second)["stage"], self.job.result["processed"]), ("Audi", "scanned", 1))

    def test_thumbnail_is_made_while_the_photo_is_open(self):
        self.server.automate({"mode": "local", "files": self.files(1)})
        self.assertTrue((cfg.data_dir / "thumbs" / "1.jpg").is_file())

    def test_duplicates_write_only_changes(self):
        a, b = self.photo("KK418BH"), self.photo("KK418BH")
        c = self.photo("KK419BH", dup_of=a, dup_kind="same_plate")
        self.assertEqual(duplicates.mark(), {"same_plate": 1})
        self.assertEqual([db.get(i)["dup_of"] for i in (a, b, c)], [None, a, None])
        changed = db.conn().total_changes
        duplicates.mark()
        self.assertEqual(db.conn().total_changes, changed)

    def test_removing_many_photos_clears_links(self):
        a, b = self.photo("KK418BH"), self.photo("KK418BH", dup_of=1, dup_kind="same_plate")
        db.log_upload(a, "failed", "x")
        self.assertEqual(self.server.remove({"filter": {"view": "all", "q": "foto1"}})["removed"], 1)
        self.assertEqual((db.get(b)["dup_of"], db.q1("SELECT photo_id FROM upload_log")["photo_id"]), (None, None))


if __name__ == "__main__":
    unittest.main()
