"""Učenie z odoslaných fotiek: podoba stránky po nahratí a voľby vo formulári."""
import json
import unittest

from helpers import AppTest

from app import db, learning

FORM = "https://platesmania.com/sk/add"


def landing(url, alerts=(), **more):
    return {"url": url, "form": FORM, "origin": "https://platesmania.com", "title": "", "alerts": list(alerts), "links": {}, **more}


class LearningTest(AppTest):
    def test_page_signature_ignores_numbers_country_and_plate(self):
        key = learning.landing_key
        self.assertEqual(key(landing("https://platesmania.com/sk/user123?ok=5"), FORM), key(landing("https://platesmania.com/cz/user9?ok=7"), FORM))
        self.assertNotEqual(key(landing("https://platesmania.com/sk/user1"), FORM), key(landing("https://platesmania.com/sk/gallery1"), FORM))
        same = key(landing(FORM, ["Photo KK 418BH was added"]), FORM, "KK418BH")
        self.assertEqual(same, key(landing(FORM, ["Photo BA 123AB was added"]), FORM, "BA123AB"))
        # Formulár bez hlásenia sa od prázdneho formulára nedá odlíšiť.
        self.assertIsNone(key(landing(FORM), FORM))
        self.assertIsNone(key(None, FORM))

    def test_confirmed_upload_teaches_the_page(self):
        page = landing("https://platesmania.com/user15?uploaded=1")
        row = db.get(self.photo(landing=page))
        self.assertFalse(learning.is_success(page, FORM, page["origin"]))
        self.assertTrue(learning.learn_success(row))
        self.assertTrue(learning.is_success(landing("https://platesmania.com/user15?uploaded=2"), FORM, page["origin"]))
        self.assertFalse(learning.is_success(landing("https://platesmania.com/login"), FORM, page["origin"]))
        self.assertFalse(learning.is_success(page, FORM, "https://example.com"))
        self.assertIsNone(learning.learn_success(db.get(self.photo())))

    def test_form_choices_and_corrections(self):
        row = db.get(self.photo("CA09901", make="Mercedes-Benz", model="E-Class", plate_rows=2))
        form = {"type": {"label": "Provisional (C(A) 12345)"}, "look": {"label": "Two-row plate"}, "make": {"label": "Mercedes-Benz"},
                "model": {"label": "E-Klasse"}, "generation": {"label": "5th gen"}, "tags": [],
                "plate": [{"text": "CA"}, {"text": "09901"}]}
        self.assertEqual(learning.learn_form(row, form), {"generation": "5th gen"})
        self.assertEqual(learning.best("type", learning.type_key(row)), "Provisional (C(A) 12345)")
        self.assertEqual(learning.best("look", learning.look_key(row)), "Two-row plate")
        self.assertEqual(learning.best("model", "mercedesbenz|eclass"), "E-Klasse")
        self.assertIsNone(learning.best("make", "mercedesbenz"))  # Rovnaký názov netreba ukladať.
        self.assertEqual(learning.known("trusted", "SK"), ["ok"])
        # Používateľ na webe opravil ŠPZ aj auto.
        other = form | {"make": {"label": "Audi"}, "model": {"label": "A6"}, "plate": [{"text": "CB"}, {"text": "09901"}], "tags": ["taxicab"]}
        changes = learning.learn_form(row, other)
        self.assertEqual((changes["plate"], changes["make"], changes["model"], json.loads(changes["tags"])), ("CB09901", "Audi", "A6", ["taxicab"]))
        self.assertEqual(learning.learn_form(row, None), {})

    def test_uncertain_choice_is_not_used(self):
        for value, times in (("A", 3), ("B", 2)):
            for _ in range(times):
                learning.remember("type", "k", value)
        self.assertEqual(learning.best("type", "k"), "A")
        learning.remember("type", "k", "B")
        self.assertIsNone(learning.best("type", "k"))

    def test_overview_is_readable_and_can_be_forgotten(self):
        learning.remember("type", "SK|provisional|LLDDDDD", "Provisional")
        learning.remember("gallery", "https://platesmania.com|SK", "/sk/add")
        texts = [r["text"] for r in learning.overview()]
        self.assertEqual(texts, ["Slovensko → /sk/add", "Slovensko, dočasná alebo dovozová, AB12345 → Provisional"])
        self.assertEqual(learning.forget("type", "SK|provisional|LLDDDDD"), 1)
        self.assertEqual(learning.forget(), 1)
        self.assertEqual(learning.overview(), [])


if __name__ == "__main__":
    unittest.main()
