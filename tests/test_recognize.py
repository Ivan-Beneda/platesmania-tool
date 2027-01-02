"""Hľadanie tabuliek na celej fotke aj po častiach. Detektor a OCR nahrádza jednoduchá napodobenina."""
import unittest
from types import SimpleNamespace
from unittest.mock import patch

import numpy as np

from helpers import AppTest

from app import plates, recognize
from app.config import cfg


class Detector:
    """Vidí jedinú tabuľku. Na príliš malom obraze ju nenájde a zo vzdialenosti odreže jej koniec."""

    def __init__(self, box, smallest=.1, trim=0):
        self.box, self.smallest, self.trim, self.windows = box, smallest, trim, []

    def predict(self, part):
        x, y, high = map(int, part[0, 0])  # Každý bod skúšobnej fotky nesie vlastnú polohu.
        x0, y0 = x + 256 * (high % 16), y + 256 * (high // 16)
        h, w = part.shape[:2]
        self.windows.append((x0, y0, w, h))
        x1, y1, x2, y2 = self.box
        if (x2 - x1) / w < self.smallest:
            return []
        if self.trim and (x2 - x1) / w < .15:
            x2 -= self.trim
        x1, y1, x2, y2 = max(x1 - x0, 0), max(y1 - y0, 0), min(x2 - x0, w), min(y2 - y0, h)
        if x2 - x1 < 10 or y2 - y1 < 5:
            return []
        return [SimpleNamespace(bounding_box=SimpleNamespace(x1=x1, y1=y1, x2=x2, y2=y2), confidence=.9)]


class DetectionTest(AppTest):
    def find(self, box, **kw):
        ys, xs = np.mgrid[0:3000, 0:4000]
        img = np.stack([xs % 256, ys % 256, xs // 256 + ys // 256 * 16], axis=2).astype(np.uint8)
        detector = Detector(box, **kw)
        alpr = SimpleNamespace(detector=detector, ocr=SimpleNamespace(ocr_model=None))
        read = lambda _ocr, _img, b: {"text": "CELÁ" if b == box else "ČASŤ", "conf": .99}  # noqa: E731
        with patch.object(recognize, "get_alpr", return_value=alpr), patch.object(recognize, "_read", side_effect=read):
            return [i["text"] for i in recognize.detect_plates(img)], detector

    def test_plate_on_the_whole_photo(self):
        self.assertEqual(self.find((1500, 1500, 2500, 1700))[0], ["CELÁ"])

    def test_small_plate_is_read_up_close(self):
        # Zo vzdialenosti chýba koniec tabuľky, zblízka je celá.
        found, detector = self.find((1500, 1500, 1900, 1580), smallest=.08, trim=80)
        self.assertEqual((found, len(detector.windows)), (["CELÁ"], 2))

    def test_plate_on_the_border_of_tiles_is_never_read_as_a_half(self):
        for box in [(2200, 1500, 2500, 1560), (1500, 1100, 1800, 1160), (1550, 1250, 1950, 1330)]:
            with self.subTest(box=box):
                self.assertEqual(self.find(box, smallest=.1)[0], ["CELÁ"])

    def test_plate_wider_than_a_tile_is_joined(self):
        self.assertEqual(self.find((700, 1400, 3300, 1700), smallest=.68)[0], ["CELÁ"])

    def test_search_by_tiles_can_be_disabled(self):
        cfg["recognition"]["tile_fallback"] = False
        found, detector = self.find((2200, 1500, 2500, 1560), smallest=.1)
        self.assertEqual((found, len(detector.windows)), ([], 1))


class InterpretTest(AppTest):
    def item(self, text, regions, **kw):
        return {"text": text, "conf": .99, "regions": regions, "chars": [], "rows": 1, "votes": 3, "det_conf": .9,
                "bbox": [.1, .1, .3, .2], "area": 100, **kw}

    def test_country_by_shape_and_place(self):
        found = recognize.interpret(self.item("BA123AB", {"ES": .5, "SK": .4}))
        self.assertEqual((found["plate"], found["plate_country"]), ("BA123AB", "SK"))
        found = recognize.interpret(self.item("12345", {"": .9}), "AE")
        self.assertEqual(found["plate_country"], "AE")

    def test_fixed_character_is_offered_for_review(self):
        found = recognize.interpret(self.item("BAI23AB", {"SK": .9}))
        self.assertEqual(found["plate"], "BA123AB")
        self.assertEqual(plates.normalize(found["plate_alt"]), "BAI23AB")

    def test_most_relevant_plate(self):
        near, far = self.item("KK418BH", {"SK": .9}, area=9000), self.item("BA123AB", {"SK": .9}, area=300)
        self.assertEqual(recognize.best_plate([far, near])["text"], "KK418BH")
        self.assertIsNone(recognize.best_plate([]))


if __name__ == "__main__":
    unittest.main()
