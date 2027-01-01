"""Izolovaný test výberu galérie a rozdelených polí ŠPZ. Všetky požiadavky zachytí Playwright."""
import sys
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from PIL import Image
from playwright.sync_api import sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

BASE = "http://127.0.0.1:8001"
PICK = """
<select id="mySelect" name="country">
  <option value="si">Slovenia</option><option value="sk">Slovakia</option><option value="cz">Czechia</option>
</select>
<button id="checkbutton" type="button" onclick="location.href='/'+mySelect.value+'/add'">Next</button>
"""
FORM = """
<form method="post" action="/submit" enctype="multipart/form-data">
  <input id="filename" type="file">
  <select name="marka"><option value="1">Skoda</option></select>
  <select name="model"><option value="1">Citigo</option></select>
  {plate}
  <button type="submit">Submit</button>
</form>
"""
SK = """
<select id="ctype" onchange="const vanity=this.value==='9';
    document.querySelector('#ordinary').hidden=vanity; document.querySelector('#nomerpl').hidden=!vanity">
  <option value="1">Standard</option><option value="9">Vanity Plates</option>
</select>
<span id="ordinary"><select id="region"><option>-</option><option>BA</option></select><input id="digit"></span>
<input id="let2"><input id="nomerpl" hidden>
"""
CZ = """
<select id="ctype"><option value="1">Standard</option></select>
<input id="b1"><select id="region"><option>-</option><option>A</option></select>
<input id="b2"><input id="digit1">
"""


class CountryForms(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        from app.config import DEFAULTS, cfg

        folder = cls.enterClassContext(TemporaryDirectory())
        settings = deepcopy(DEFAULTS)
        settings["data_dir"] = folder
        settings["upload"].update(base_url=BASE, auto_submit=True)
        for field in settings["upload"]["fields"]:
            field["wait_after_ms"] = 0
        cls.enterClassContext(patch.object(cfg, "data", settings))
        from app.uploader import FormError, Uploader

        cls.error = FormError
        cls.uploader = Uploader()
        cls.photo = Path(folder) / "photo.jpg"
        Image.new("RGB", (64, 32), "white").save(cls.photo)
        pw = cls.enterClassContext(sync_playwright())
        cls.browser = pw.chromium.launch(headless=True)
        cls.addClassCleanup(cls.browser.close)

    def setUp(self):
        self.page = self.browser.new_page()
        self.addCleanup(self.page.close)
        self.requests = []
        pages = {"/add": PICK, "/sk/add": FORM.format(plate=SK), "/cz/add": FORM.format(plate=CZ)}

        def intercept(route):
            path = route.request.url.removeprefix(BASE)
            self.requests.append((route.request.method, path))
            if route.request.method != "GET" or path not in pages:
                route.abort()
                return
            route.fulfill(content_type="text/html", body=pages[path])

        self.page.route("**/*", intercept)
        self.uploader._goto_add(self.page)
        self.assertEqual(self.page.locator("input[type=file]").count(), 0)

    def fill(self, country, plate):
        values = {"country": country, "plate": plate, "file": str(self.photo), "make": "Škoda", "model": "Citigo"}
        warnings = self.uploader._fill(self.page, values, trial=True)
        expected = f"/{country.lower()}/add"
        self.assertEqual(self.requests, [("GET", "/add"), ("GET", expected)])
        self.assertEqual(self.page.url, BASE + expected)
        self.assertEqual(self.page.locator("#filename").evaluate("el => el.files[0].name"), self.photo.name)
        return warnings

    def fields(self, *ids):
        return [self.page.locator("#" + name).input_value() for name in ids]

    def test_slovak(self):
        self.assertEqual(self.fill("SK", "BA012AB"), [])
        self.assertEqual(self.fields("ctype", "region", "digit", "let2", "nomerpl"), ["1", "BA", "012", "AB", ""])

    def test_vanity(self):
        self.assertTrue(self.fill("SK", "BATEST1"))
        self.assertEqual(self.fields("ctype", "let2", "nomerpl", "digit"), ["9", "BA", "TEST1", ""])

    def test_czech(self):
        self.assertEqual(self.fill("CZ", "1AB0234"), [])
        self.assertEqual(self.fields("b1", "region", "b2", "digit1"), ["1", "A", "B", "0234"])

    def test_malformed_plate(self):
        self.assertTrue(any("ŠPZ" in warning for warning in self.fill("SK", "ABC")))
        self.assertEqual(self.fields("region", "digit", "let2", "nomerpl"), ["-", "", "", ""])

    def test_missing_country(self):
        with self.assertRaisesRegex(self.error, "nie je v ponuke"):
            self.fill("PL", "WA12345")
        self.assertEqual(self.requests, [("GET", "/add")])


if __name__ == "__main__":
    unittest.main()
