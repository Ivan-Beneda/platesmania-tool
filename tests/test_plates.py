"""Tvary ŠPZ sveta, oprava zameniteľných znakov a určenie krajiny."""
import unittest

import helpers  # noqa: F401 - nastaví cestu k aplikácii

from app import countries, plates


class PlatesTest(unittest.TestCase):
    def test_formats_are_valid_and_match_known_countries(self):
        for iso in plates.FORMATS:
            with self.subTest(iso=iso):
                self.assertIn(iso, countries.COUNTRIES)
                self.assertTrue(plates.shapes(iso))
                self.assertLessEqual({s.kind for s in plates.shapes(iso)}, set(plates.KINDS))

    def test_ordinary_plates_keep_their_text(self):
        known = {"SK": ["BA123AB", "AA602BZ", "KK418BH"], "CZ": ["1AB0234", "9T12345", "1AAA000"], "AT": ["W12345A"],
                 "DE": ["BMA1234"], "PL": ["WA12345", "KR1234A"], "HU": ["ABC123", "AABB123"], "CH": ["VD967655"],
                 "UA": ["AA1234BB"], "IT": ["AB123CD"], "FR": ["AB123CD"], "GB": ["AB12CDE"], "ES": ["1234BCD"],
                 "BE": ["1ABC234"], "NL": ["AB12CD", "12ABC3"], "RO": ["B123ABC"], "AU": ["ABC12D"], "BR": ["ABC1D23"],
                 "KZ": ["123ABC02"], "AE": ["A12345"], "TR": ["34ABC123"]}
        for iso, values in known.items():
            for text in values:
                with self.subTest(iso=iso, text=text):
                    found = plates.read(iso, text)
                    self.assertEqual((found.text, found.kind, found.changed), (text, "standard", False))

    def test_special_kinds(self):
        for iso, text, kind in [("SK", "ZVL4IAM", "vanity"), ("SK", "CA09901", "provisional"), ("SK", "EL123AB", "ev"),
                                ("SK", "BAVA123", "transit"), ("SK", "BA123YA", "trailer"), ("DE", "BMA1234E", "ev"),
                                ("DE", "HHAB12H", "historic"), ("CZ", "EL123AB", "ev"), ("FR", "WW123AB", "provisional"),
                                ("GB", "A123BCD", "old"), ("NO", "EL12345", "ev")]:
            with self.subTest(text=text):
                self.assertEqual(plates.read(iso, text).kind, kind)

    def test_confusable_characters_are_fixed_by_position(self):
        for iso, text, expected in [("SK", "BAI23AB", "BA123AB"), ("SK", "8A123AB", "BA123AB"), ("SK", "BAO12AB", "BA012AB"),
                                    ("CZ", "1ABO234", "1AB0234"), ("IT", "ABI23CD", "AB123CD")]:
            with self.subTest(text=text):
                found = plates.read(iso, text)
                self.assertEqual((found.text, found.changed), (expected, True))
        # Pravdepodobnosti z modelu rozhodnú aj o menej bežnej zámene.
        chars = [[["B", .9]], [["A", .9]], [["7", .55], ["1", .44]], [["2", .9]], [["3", .9]], [["A", .9]], [["B", .9]]]
        self.assertEqual(plates.read("SK", "BA723AB", chars).text, "BA723AB")

    def test_country_uses_model_shape_and_location(self):
        # Model pri samotnom texte váhal medzi Španielskom a Slovenskom. Tvar rozhodne.
        country, share = plates.choose_country({"ES": .5, "SK": .45}, "BA123AB")
        self.assertEqual(country, "SK")
        self.assertGreater(share, .8)
        self.assertEqual(plates.choose_country({"SK": .5, "CZ": .5}, "1AB0234")[0], "CZ")
        self.assertEqual(plates.choose_country({}, "BA123AB"), (None, 0.0))
        strong, _ = plates.choose_country({"CH": .99}, "VD967655", location="SK", home="SK")
        self.assertEqual(strong, "CH")

    def test_automatic_sending_allows_only_ordinary_plates(self):
        for iso, text, allowed in [("SK", "BA123AB", True), ("SK", "XX123AB", False), ("SK", "BAHELLO", False),
                                   ("CZ", "1AAA000", True), ("CZ", "BA123AB", False), ("US", "7ABC123", True), ("ZZ", "AB123", False)]:
            with self.subTest(text=text):
                self.assertEqual(plates.standard(iso, text), allowed)

    def test_groups_for_split_fields(self):
        self.assertEqual(plates.groupings("SK", "KK418BH"), [["KK", "418", "BH"]])
        self.assertEqual(plates.groupings("CZ", "1AAA000"), [["1", "A", "AA", "000"]])
        self.assertGreater(len(plates.groupings("DE", "BMA1234")), 1)  # B-MA 1234 alebo BM-A 1234
        self.assertEqual(plates.split_typed("b-ma 1234"), ["B", "MA", "1234"])
        for iso, text, shown in [("SK", "KK418BH", "KK 418BH"), ("SK", "C123AB", "C 123AB"), ("SK", "CA09901", "CA 09901"),
                                 ("CZ", "1AB0234", "1AB 0234"), ("CZ", "1AAA000", "1AA A000"), ("PL", "KR1234A", "KR 1234A"),
                                 ("GB", "AB12CDE", "AB12 CDE"), ("IT", "AB123CD", "AB 123 CD"), ("US", "7ABC123", "7ABC123")]:
            self.assertEqual(plates.pretty(iso, text), shown)
        self.assertEqual(plates.pretty("DE", "BMA1234", ["B", "MA", "1234"]), "B MA 1234")
        self.assertEqual(plates.pretty("XX", "ABC"), "ABC")

    def test_normalization(self):
        self.assertEqual(plates.normalize("kk-418 bh"), "KK418BH")
        self.assertEqual(plates.normalize("А123ВС 77"), "A123BC77")  # cyrilika
        self.assertEqual(plates.signature("ZV123AB"), "LLDDDLL")
        self.assertEqual(plates.example("LLDDDLL"), "AB123CD")


class CountriesTest(unittest.TestCase):
    def test_gallery_option_by_name_and_code(self):
        offer = [("si", "Slovenia"), ("sk", "Slovakia"), ("cz", "Czechia"), ("uk", "United Kingdom"), ("gi", "Gibraltar (UK)"),
                 ("ax", "Åland (FI)"), ("us", "USA")]
        for iso, value in [("SK", "sk"), ("CZ", "cz"), ("GB", "uk"), ("GI", "gi"), ("AX", "ax"), ("US", "us"), ("PL", None), ("", None)]:
            with self.subTest(iso=iso):
                self.assertEqual(countries.find_option(iso, offer), value)

    def test_model_regions(self):
        for name, iso in [("Slovakia", "SK"), ("Czechia", "CZ"), ("United States of America", "US"), ("Unknown", None), ("", None),
                          ("north macedonia", "MK"), ("sk", "SK")]:
            self.assertEqual(countries.region_to_iso(name), iso)


if __name__ == "__main__":
    unittest.main()
