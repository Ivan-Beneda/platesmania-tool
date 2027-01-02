"""Výber typu, vzhľadu a rozdelenie ŠPZ do polí podľa ponuky webu. Bez prehliadača."""
import unittest

from helpers import AppTest

from gallery import SK_LOOKS, SK_REGIONS, SK_TYPES

from app import learning, pmform

TYPES = [(str(v), label) for v, label in SK_TYPES]
LOOKS = [(str(v), label) for v, label in SK_LOOKS]


def field(key, x, options=None, max_length=0, y=0):
    return {"index": x, "tag": "SELECT" if options is not None else "INPUT", "key": key, "max": max_length, "x": x * 50, "y": y, "h": 30,
            "value": "", "options": [(str(i), o) for i, o in enumerate(options)] if options is not None else []}


class FormChoices(AppTest):
    def test_type_on_the_slovak_form(self):
        for plate, expected, sure in [("KK418BH", "1", True), ("AA602BZ", "1", True), ("ZVL4IAM", "9", True), ("EL123AB", "12", True),
                                      ("CA09901", "20", True), ("C123AB", "21", True), ("BAVA123", "3", True), ("VA123AB", "14", True),
                                      ("BAM123", "5", True), ("BAH123", "6", True), ("BAS123", "7", True), ("EE12345", "13", True)]:
            with self.subTest(plate=plate):
                value, _, certain = pmform.choose_type(TYPES, {"plate": plate, "plate_country": "SK"})
                self.assertEqual((value, certain), (expected, sure))
        # Zvolený typ má prednosť pred tvarom.
        self.assertEqual(pmform.choose_type(TYPES, {"plate": "BA123AB", "plate_country": "SK", "plate_type": "motorcycle"})[0], "2")
        self.assertIsNone(pmform.choose_type([], {"plate": "BA123AB"}))

    def test_type_labels_of_other_countries(self):
        offer = [("1", "Regular plates"), ("2", "Motorbike"), ("7", "Temporary plates"), ("8", "Electric vehicles"), ("9", "Oldtimer")]
        for plate, iso, expected in [("BMA1234", "DE", "1"), ("BMA1234E", "DE", "8"), ("BMA1234H", "DE", "9"), ("WW123AB", "FR", "7"),
                                     ("12345", "AE", "1")]:
            with self.subTest(plate=plate):
                self.assertEqual(pmform.choose_type(offer, {"plate": plate, "plate_country": iso})[0], expected)
        # Ponuka bez známeho slova sa dá použiť, používateľ ju však overí.
        value, _, sure = pmform.choose_type([("4", "Typ A"), ("5", "Typ B")], {"plate": "EL12345", "plate_country": "NO"})
        self.assertEqual((value, sure), ("4", False))

    def test_look(self):
        for fields, expected in [({"plate": "KK418BH"}, "1"), ({"plate": "AA602BZ"}, "11"), ({"plate": "CA09901", "plate_rows": 2}, "4"),
                                 ({"plate": "AA602BZ", "plate_rows": 2}, "12")]:
            with self.subTest(fields=fields):
                self.assertEqual(pmform.choose_look(LOOKS, {"plate_country": "SK", **fields})[0], expected)
        row = {"plate_country": "SK", "plate": "KK418BH"}
        learning.remember("look", learning.look_key(row), LOOKS[1][1])
        self.assertEqual(pmform.choose_look(LOOKS, row)[0], "2")

    def test_plate_is_split_into_visible_fields(self):
        sk = [field("region", 0, ["-", *SK_REGIONS]), field("digit", 1, max_length=3), field("let2", 2, max_length=2)]
        vanity = [field("let2", 0, max_length=2), field("nomerpl", 1, max_length=5)]
        cz = [field("b1", 0, max_length=1), field("region", 1, list("ABCEHJKLMPSTUZ")), field("b2", 2, max_length=1), field("digit1", 3, max_length=4)]
        cz_prague = [field("b1", 0, max_length=1), field("region", 1, list("ABCEHJKLMPSTUZ")), field("let1", 2, max_length=2), field("digit1", 3, max_length=3)]
        for iso, plate, fields, expected in [("SK", "KK418BH", sk, ["KK", "418", "BH"]), ("SK", "ZVL4IAM", vanity, ["ZV", "L4IAM"]),
                                             ("CZ", "1AB0234", cz, ["1", "A", "B", "0234"]), ("CZ", "1AAA000", cz_prague, ["1", "A", "AA", "000"]),
                                             ("IT", "AB123CD", [field("nomer", 0, max_length=10)], ["AB123CD"]),
                                             ("PL", "WA12345", [field("let1", 0, max_length=3), field("digit", 1, max_length=5)], ["WA", "12345"])]:
            with self.subTest(plate=plate):
                parts, clear = pmform.split(fields, {"plate": plate, "plate_country": iso})
                self.assertEqual(([p["text"] for p in parts], clear), (expected, True))

    def test_ambiguous_split_uses_typed_separators(self):
        de = [field("region", 0, ["B", "BM", "M"]), field("let1", 1, max_length=2), field("digit", 2, max_length=4)]
        parts, clear = pmform.split(de, {"plate": "BMA1234", "plate_country": "DE"})
        self.assertFalse(clear)
        for typed, expected in [("B MA 1234", ["B", "MA", "1234"]), ("BM-A 1234", ["BM", "A", "1234"])]:
            parts, clear = pmform.split(de, {"plate": "BMA1234", "plate_country": "DE", "plate_text": typed})
            self.assertEqual(([p["text"] for p in parts], clear), (expected, True))

    def test_plate_that_does_not_fit_is_left_to_the_user(self):
        sk = [field("region", 0, ["BA", "KK"]), field("digit", 1, max_length=3), field("let2", 2, max_length=2)]
        self.assertEqual(pmform.split(sk, {"plate": "ABCDEFGH", "plate_country": "SK"}), ([], False))
        self.assertEqual(pmform.split(sk, {"plate": "", "plate_country": "SK"}), ([], False))

    def test_vehicle_names(self):
        makes = [("0", "I don`t know"), ("1", "Mercedes-Benz"), ("2", "Skoda"), ("3", "VW"), ("500", "Fiat")]
        for make, expected in [("Škoda", "2"), ("Mercedes-Benz", "1"), ("Volkswagen", "3"), ("500", None), ("Lada", None)]:
            with self.subTest(make=make):
                found = pmform.match_name(makes, [make, *pmform.MAKE_NAMES.get(pmform.name_key(make), [])])
                self.assertEqual(found and found[0], expected)
        models = [("1", "E-Klasse"), ("2", "EQE"), ("3", "GLC-Klasse"), ("4", "Octavia"), ("5", "3-Series"), ("6", "500"), ("7", "500L"), ("8", "500L")]
        for make, model, expected in [("Mercedes-Benz", "E-Class", "1"), ("Mercedes-Benz", "GLC", "3"), ("BMW", "3 Series", "5"),
                                      ("Fiat", "500", "6"), ("Fiat", "500L", None), ("Škoda", "Octav", None)]:
            with self.subTest(model=model):
                found = pmform.match_name(models, pmform.model_names(make, model))
                self.assertEqual(found and found[0], expected)


if __name__ == "__main__":
    unittest.main()
