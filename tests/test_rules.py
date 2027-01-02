"""Pravidlá PlatesMania a príprava odosielanej kópie. Originál sa nesmie zmeniť."""
import hashlib
import io
import json
import unittest
from pathlib import Path
from unittest.mock import patch

import cv2
import numpy as np
import piexif
from PIL import Image, ImageDraw

from helpers import AppTest, picture

from app import db, photo, rules
from app.config import cfg


class CropTest(AppTest):
    def test_allowed_ratios(self):
        for size, name in [((1200, 900), "4:3"), ((1920, 1080), "16:9"), ((900, 900), "1:1"), ((1500, 1000), "3:2"), ((1400, 1000), "7:5"),
                           ((1250, 1000), "5:4"), ((4032, 3024), "4:3"), ((900, 1200), None), ((1000, 999), None), ((1200, 850), None)]:
            with self.subTest(size=size):
                self.assertEqual(rules.ratio_name(*size), name)

    def test_automatic_crop_is_allowed_largest_and_keeps_the_plate(self):
        for size in [(900, 1200), (3024, 4032), (1200, 781), (2400, 1000), (1000, 707)]:
            for bbox in (None, [.4, .85, .6, .9], [.02, .1, .2, .14], [.8, .5, .99, .56]):
                with self.subTest(size=size, bbox=bbox):
                    crop = rules.plan_crop(*size, bbox)
                    x1, y1, x2, y2 = rules.crop_pixels(crop, *size)
                    self.assertTrue(rules.ratio_name(x2 - x1, y2 - y1))
                    self.assertTrue(0 <= x1 < x2 <= size[0] and 0 <= y1 < y2 <= size[1])
                    if bbox:
                        self.assertTrue(x1 <= bbox[0] * size[0] + 1 and x2 >= bbox[2] * size[0] - 1)
                        self.assertTrue(y1 <= bbox[1] * size[1] + 1 and y2 >= bbox[3] * size[1] - 1)
        self.assertIsNone(rules.plan_crop(1200, 900, [.4, .6, .6, .7]))

    def test_zoom_contains_the_car_and_minimum_size(self):
        crop = rules.plan_crop(4000, 3000, [.48, .55, .54, .57], zoom=True)
        w, h = (lambda b: (b[2] - b[0], b[3] - b[1]))(rules.crop_pixels(crop, 4000, 3000))
        self.assertTrue(w < 2000 and w >= 640 and h >= 480 and rules.ratio_name(w, h))
        # Keď auto vypĺňa celý záber, priblíženie ho neodreže.
        full = rules.plan_crop(900, 1200, [.34, .64, .66, .7], zoom=True)
        self.assertEqual(full["ratio"], "1:1")

    def test_dark_borders_of_a_screenshot_are_removed(self):
        img = np.random.default_rng(1).integers(40, 200, (900, 1200, 3), np.uint8)
        img[:120], img[-120:] = 0, 0
        x1, y1, x2, y2 = rules.content_frame(img)
        self.assertEqual((x1, x2), (0, 1))
        self.assertAlmostEqual(y1, 122 / 900, 2)
        self.assertAlmostEqual(y2, 778 / 900, 2)
        self.assertIsNone(rules.content_frame(img[200:600]))

    def test_user_choice_wins(self):
        row = {"width": 900, "height": 1200, "crop": json.dumps({"mode": "off"})}
        self.assertEqual(rules.final_size(row), (900, 1200))
        row["crop"] = json.dumps({"box": [0, 0, 1, .5625], "ratio": "4:3", "mode": "manual"})
        self.assertEqual(rules.final_size(row), (900, 675))
        row["crop"] = None
        self.assertEqual(rules.final_size(row), (900, 900))
        cfg["photo"]["auto_crop"] = False
        self.assertEqual(rules.final_size(row), (900, 1200))


class ContentTest(AppTest):
    def _marked(self, seed, scale=1.0, corner=True):
        rng = np.random.default_rng(seed)
        img = cv2.GaussianBlur(rng.integers(0, 255, (900, 1200, 3), np.uint8), (0, 0), 3)
        mark = cv2.imdecode(np.frombuffer(__import__("base64").b64decode(rules._MARK), np.uint8), cv2.IMREAD_GRAYSCALE)
        mark = cv2.resize(mark, None, fx=scale, fy=scale).astype(np.float32)[..., None] / 255
        h, w = mark.shape[:2]
        y, x = (900 - round(47 * scale), 1200 - round(148 * scale)) if corner else (200, 200)
        part = img[y:y + h, x:x + w].astype(np.float32)
        img[y:y + h, x:x + w] = (part * (1 - .45 * mark) + 255 * .45 * mark).clip(0, 255).astype(np.uint8)
        return img

    def test_watermark_of_the_advertising_site(self):
        for seed, scale in [(1, 1.0), (2, 1.0), (3, 1.3)]:
            with self.subTest(seed=seed):
                self.assertEqual(rules.watermark(self._marked(seed, scale)), "Bazoš")
        for seed in range(4, 14):
            plain = cv2.GaussianBlur(np.random.default_rng(seed).integers(0, 255, (900, 1200, 3), np.uint8), (0, 0), 2)
            self.assertEqual(rules.watermark(plain), "")
        self.assertEqual(rules.watermark(np.full((900, 1200, 3), 120, np.uint8)), "")

    def test_face_model_is_present_and_finds_nothing_in_noise(self):
        self.assertTrue(rules._MODEL.is_file(), "Chýba model na hľadanie tvárí.")
        self.assertEqual(hashlib.sha256(rules._MODEL.read_bytes()).hexdigest(),
                         "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4")
        noise = np.random.default_rng(1).integers(0, 255, (600, 800, 3), np.uint8)
        self.assertEqual(rules.faces(noise), [])

    def test_photo_from_older_version_is_inspected_once(self):
        pid = self.photo(size=(900, 1200), faces=None, watermark=None)
        row = rules.ensure(db.get(pid))
        self.assertEqual((row["faces"], row["watermark"]), ("[]", ""))
        self.assertEqual(json.loads(row["crop"])["ratio"], "1:1")
        with patch.object(rules, "inspect", side_effect=AssertionError("Druhá kontrola")):
            rules.ensure(row)


class ChecksTest(AppTest):
    def levels(self, **fields):
        return {c["id"]: c["level"] for c in rules.checks(db.get(self.photo(**fields)))}

    def test_complete_photo_needs_nothing(self):
        found = rules.checks(db.get(self.photo()))
        self.assertEqual([c for c in found if c["level"] in ("bad", "warn")], [])

    def test_problems(self):
        for name, level, fields in [
            ("plate", "bad", {"plate": ""}), ("plate", "bad", {"plate_country": None}), ("plate", "warn", {"plate_conf": .5}),
            ("plate", "warn", {"plate_alt": "KK418BN"}), ("country", "warn", {"country_conf": .3}), ("type", "info", {"plate": "ZVL4IAM"}),
            ("ratio", "bad", {"size": (900, 1200), "crop": {"mode": "off"}}), ("ratio", "bad", {"size": (600, 450)}),
            ("ratio", "info", {"size": (900, 1200)}), ("watermark", "bad", {"watermark": "Bazoš"}), ("car", "warn", {"make": None}),
            ("car", "warn", {"model": None}), ("place", "warn", {"place": None, "lat": None, "lon": None}),
            ("origin", "warn", {"camera": None, "date_src": "file"}), ("duplicate", "bad", {"dup_kind": "similar", "dup_of": 1}),
            ("faces", "info", {"faces": [[.1, .1, .2, .2]]}), ("faces", "warn", {"faces": [[.1, .1, .2, .2]], "keep_faces": 1}),
            ("vehicle", "warn", {"bbox": [.5, .5, .52, .51]})]:
            with self.subTest(name=name, level=level, fields=fields):
                self.assertEqual(self.levels(**fields).get(name), level)
                db.x("DELETE FROM photos")

    def test_dismissed_warning_stays_visible_but_does_not_block(self):
        pid = self.photo(watermark="Bazoš", dismissed=["watermark"])
        found = next(c for c in rules.checks(db.get(pid)) if c["id"] == "watermark")
        self.assertEqual((found["level"], rules.blocking(db.get(pid))), ("ok", []))
        # Presná kópia sa potvrdiť nedá.
        pid = self.photo(dup_kind="exact", dup_of=1, dismissed=["duplicate"])
        self.assertEqual(len(rules.blocking(db.get(pid))), 1)

    def test_two_photos_of_the_same_car(self):
        first = self.photo(upload_status="done")
        second = self.photo()
        self.assertEqual(self.level(second), "warn")
        db.update(second, upload_status="queued")
        self.assertEqual(self.level(self.photo()), "bad")
        self.assertEqual(self.level(self.photo(plate_country="CZ")), None)
        db.x("DELETE FROM photos WHERE id=?", (first,))

    def level(self, pid):
        return next((c["level"] for c in rules.checks(db.get(pid)) if c["id"] == "same"), None)


class CopyTest(AppTest):
    def test_compliant_photo_is_sent_byte_for_byte(self):
        row = db.get(self.photo())
        self.assertEqual(photo.prepare(row), Path(row["src_path"]).read_bytes())
        self.assertFalse(photo.needs_edit(row))

    def test_crop_blur_and_clean_details(self):
        path = picture(self.root / "portret.jpg", (900, 1200), 7, gps=(48.377, 17.587), thumbnail=True)
        draw = Image.open(path)
        exif = draw.info["exif"]
        ImageDraw.Draw(draw).rectangle((300, 500, 420, 640), fill="white")
        draw.save(path, quality=95, exif=exif)
        before = path.read_bytes()
        pid = self.photo(size=(900, 1200), faces=[[1 / 3, 500 / 1200, 420 / 900, 640 / 1200]], blur=[[.7, .4, .8, .5]])
        db.update(pid, src_path=str(path))
        data = photo.prepare(db.get(pid))
        self.assertEqual(path.read_bytes(), before)
        sent = Image.open(io.BytesIO(data))
        self.assertEqual(sent.size, (900, 900))
        details = piexif.load(data)
        self.assertIsNone(details["thumbnail"])  # Miniatúra by ukázala pôvodnú tvár.
        self.assertEqual(details["0th"][piexif.ImageIFD.Model], b"S23")
        self.assertEqual(details["Exif"][piexif.ExifIFD.DateTimeOriginal], b"2026:05:02 10:00:00")
        self.assertAlmostEqual(details["GPS"][piexif.GPSIFD.GPSLatitude][1][0], 22)
        top = rules.crop_pixels(rules.parse_crop(db.get(pid)), 900, 1200)[1]
        for box in [(330, 560 - top, 390, 600 - top), (640, 500 - top, 700, 580 - top)]:
            part = np.asarray(sent.crop(box).convert("L"), np.float32)
            self.assertLess(float(part.std()), 30)  # Šum okolia má odchýlku približne 50.

    def test_manual_place_is_written_without_recompression(self):
        pid = self.photo(gps_src="manual", lat=-33.5, lon=151.25)
        row = db.get(pid)
        data = photo.prepare(row)
        gps = piexif.load(data)["GPS"]
        self.assertEqual((gps[1], gps[3]), (b"S", b"E"))
        same = np.asarray(Image.open(io.BytesIO(data)))
        self.assertTrue((same == np.asarray(Image.open(row["src_path"]))).all())
        cfg["photo"]["embed_details"] = False
        self.assertEqual(photo.prepare(row), Path(row["src_path"]).read_bytes())

    def test_other_formats_rotation_and_size_limit(self):
        for name in ("foto.png", "foto.webp", "foto.tiff"):
            pid = self.photo(name=name)
            self.assertEqual(Image.open(io.BytesIO(photo.prepare(db.get(pid)))).format, "JPEG")
        path = self.root / "otocena.jpg"
        Image.effect_noise((900, 1200), 40).convert("RGB").save(path, exif=piexif.dump({"0th": {piexif.ImageIFD.Orientation: 6}}))
        pid = self.photo()
        db.update(pid, src_path=str(path), crop=None)
        cfg.data["max_side_px"] = 800
        data = photo.prepare(db.get(pid))
        image = Image.open(io.BytesIO(data))
        self.assertEqual((image.size, piexif.load(data)["0th"][piexif.ImageIFD.Orientation]), ((800, 600), 1))
        cfg.data.update(max_side_px=0, max_upload_mb=.15)
        data = photo.prepare(db.get(self.photo(size=(2400, 1800))))
        self.assertLessEqual(len(data), .15 * 1024 * 1024)
        self.assertTrue(rules.ratio_name(*Image.open(io.BytesIO(data)).size))


if __name__ == "__main__":
    unittest.main()
