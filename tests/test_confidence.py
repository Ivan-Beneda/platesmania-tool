"""Kedy sa fotka smie schváliť bez používateľa."""

import json
import unittest
from copy import deepcopy
from unittest.mock import patch

from helpers import AppTest

from app import learning
from app.confidence import review_reason
from app.config import cfg


class ConfidenceTest(AppTest):
    def setUp(self):
        super().setUp()
        self.item = dict(text="BA123AB", conf=.90, region="Slovakia", region_conf=.80,
                         det_conf=.4078, bbox=[.15, .41, .32, .46], area=3000)
        self.row = dict(id=1, stage="analyzed", review="pending", upload_status="none", width=1200, height=900,
                        plate="BA123AB", plate_conf=.90, plate_country="SK", country_conf=.80,
                        bbox=json.dumps(self.item["bbox"]), make="Škoda", model="Fabia", car_src="local",
                        place="Trnava, Slovakia", camera="Samsung|S23", faces="[]", watermark="")
        self.car = dict(make="Skoda", model="Fabia", confidence=.90, source="vehicle", alternatives=[])
        self.ai = dict(make="ŠKODA", model="FABIA", confidence=.90, plate="BA123AB", country="SK")
        self.detail = {"items": [self.item], "local": self.car}

    def test_standard_plates_without_optional_exif_and_no_mutation(self):
        for plate, code, region in [("BA123AB", "SK", "Slovakia"), ("AA001AB", "SK", "SK"),
                                    ("1A23456", "CZ", "Czech Republic"), ("9AX1234", "CZ", "Czechia")]:
            with self.subTest(plate=plate):
                row = self.row | dict(plate=plate, plate_country=code)
                detail = self.detail | {"items": [self.item | dict(text=plate, region=region)]}
                before = deepcopy((row, detail))
                self.assertEqual(review_reason(row, detail, "local"), "")
                self.assertEqual((row, detail), before)

    def test_auto_approval_only_for_new_pending_and_not_duplicates(self):
        for update in ({"review": "skip"}, {"review": "ok"}, {"stage": "scanned"}, {"error": "chyba"},
                       {"dup_kind": "exact"}, {"dup_kind": "similar"}, {"dup_kind": "same_plate"},
                       {"dup_of": 3}, {"plate_alt": "BA123AC"}, {"plate": "BA222XY"},
                       {"make": "Ford", "car_src": "manual"}, {"model": "Fabia Combi"}):
            self.assertTrue(review_reason(self.row | update, self.detail, "local"), update)
        for status in ("failed", "queued", "uploading", "check", "done", "skipped"):
            self.assertTrue(review_reason(self.row | {"upload_status": status}, self.detail, "local"))

    def test_unsupported_format_or_ambiguous_plate(self):
        for plate, code in [("BAHELLO", "SK"), ("1A23", "CZ"), ("BA123AB", "CZ"), ("AB123CD", "IT"), ("CA09901", "SK"), ("ABC", "XX")]:
            row = self.row | dict(plate=plate, plate_country=code)
            detail = self.detail | {"items": [self.item | dict(text=plate, region=code)]}
            self.assertTrue(review_reason(row, detail, "local"), plate)
        for extra in [dict(text="BA123AC"), dict(bbox=[.5, .2, .8, .26]), dict(region="Italy")]:
            detail = self.detail | {"items": [self.item, self.item | extra]}
            self.assertTrue(review_reason(self.row, detail, "local"), extra)
        self.detail["items"].append(self.item | dict(bbox=[.16, .40, .32, .46]))
        self.assertEqual(review_reason(self.row, self.detail, "local"), "")

    def test_both_fresh_and_saved_confidence_must_pass(self):
        for update in [dict(plate_conf=.899), dict(country_conf=.799), dict(plate_conf=None)]:
            self.assertTrue(review_reason(self.row | update, self.detail, "local"))
        for update in [dict(conf=.899), dict(region_conf=.799), dict(det_conf=.30),
                       dict(region="Czech Republic"), dict(conf=float("nan")), dict(bbox=None)]:
            detail = self.detail | {"items": [self.item | update]}
            self.assertTrue(review_reason(self.row, detail, "local"), update)
        for name in ("min_plate_conf", "min_country_conf", "detector_conf"):
            with patch.dict(cfg["recognition"], {name: .96}):
                self.assertTrue(review_reason(self.row, self.detail, "local"), name)

    def test_unknown_high_region_score_and_gps_alone_are_not_enough(self):
        # Skutočný model vie vrátiť veľmi vysokú istotu pre triedu Unknown.
        row = self.row | dict(loc_country="SK", country_conf=1.0, plate_conf=1.0)
        self.item.update(conf=1.0, region="Unknown", region_conf=.9999989)
        self.assertTrue(review_reason(row, self.detail, "local"))
        self.item.update(region="Slovakia", region_conf=.12)
        self.assertTrue(review_reason(row, self.detail, "local"))
        self.item.update(region="Slovakia", region_conf=.76)
        self.assertEqual(review_reason(row, self.detail, "local"), "")

    def test_local_estimate_must_include_exact_model(self):
        for update in [dict(confidence=.899), dict(model=""), dict(model="Fabia Combi"),
                       dict(make="VW"), dict(confidence=True), dict(confidence=float("inf"))]:
            detail = self.detail | {"local": self.car | update, "ai": self.ai}
            self.assertTrue(review_reason(self.row, detail, "local"), update)
            self.assertTrue(review_reason(self.row, detail, "ai"), update)

    def test_ai_must_confirm_all_values(self):
        self.assertTrue(review_reason(self.row, self.detail, "ai"))
        self.detail["ai"] = self.ai
        self.assertEqual(review_reason(self.row, self.detail, "ai"), "")
        for update in [dict(plate="BA123AC"), dict(country=""), dict(make="VW"), dict(model=""),
                       dict(confidence=.899), dict(confidence="0.99")]:
            self.assertTrue(review_reason(self.row, self.detail | {"ai": self.ai | update}, "ai"), update)

    def test_other_countries_after_the_first_manual_upload(self):
        for plate, code, region in [("AB123CD", "IT", "Italy"), ("WA12345", "PL", "Poland")]:
            row = self.row | dict(plate=plate, plate_country=code)
            detail = self.detail | {"items": [self.item | dict(text=plate, region=region)]}
            self.assertIn("ručne", review_reason(row, detail, "local"))
            learning.remember("trusted", code, "ok")
            self.assertEqual(review_reason(row, detail, "local"), "")
        # Nemeckú značku možno rozdeliť viacerými spôsobmi, preto vždy čaká na používateľa.
        learning.remember("trusted", "DE", "ok")
        row = self.row | dict(plate="BMA1234", plate_country="DE")
        detail = self.detail | {"items": [self.item | dict(text="BMA1234", region="Germany")]}
        self.assertIn("rozdeliť", review_reason(row, detail, "local"))

    def test_rules_of_the_site_hold_the_photo(self):
        for update in [dict(watermark="Bazoš"), dict(place=None), dict(camera=None, date_src="file"), dict(width=600, height=450),
                       dict(faces="[[0.1,0.1,0.2,0.2]]", keep_faces=1), dict(bbox="[0.5,0.41,0.52,0.42]")]:
            with self.subTest(update=update):
                detail = self.detail | ({"items": [self.item | {"bbox": json.loads(update["bbox"])}]} if "bbox" in update else {})
                self.assertTrue(review_reason(self.row | update, detail, "local"))

    def test_missing_data_or_conflicts_block_approval(self):
        for update in [{"items": []}, {"items": [None]}, {"items": [{}]}, {"error": "výpadok"},
                       {"local": None}, {"other": "Fiat Panda"}, {"country_alt": "AT"}, {"shorter": True}]:
            self.assertTrue(review_reason(self.row, self.detail | update, "local"), update)
        self.assertTrue(review_reason(self.row, self.detail, "invalid"))


if __name__ == "__main__":
    unittest.main()
