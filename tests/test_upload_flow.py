"""Celý priebeh nahrávania v skutočnom Chromiu proti miestnej náhrade PlatesMania. Nič neopustí počítač."""
import json
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from PIL import Image

from helpers import AppTest

from gallery import Gallery

from app import db, learning
from app.config import cfg
from app.jobs import Job, jobs

SUBMIT = "setTimeout(() => document.querySelector('#addform button[type=submit]').click(), 30)"


class UploadFlow(AppTest):
    def setUp(self):
        from app.uploader import Uploader

        super().setUp()
        self.gallery = self.enterContext(Gallery())
        cfg.data["upload"].update(base_url=self.gallery.url, headless=True, submit_timeout_s=3, min_interval_s=0)
        self.tool = Uploader()
        self.user, self.reply = [], []  # kroky používateľa vo formulári a odpovede na otázku po odoslaní
        self.tool._attention = self._act
        self.addCleanup(self.tool.shutdown)

    def _act(self):
        steps = self.reply if self.tool.question else self.user
        if steps:
            step = steps.pop(0)
            step(self.tool._page) if callable(step) else self.tool._page.evaluate(step)

    def photo(self, *args, **fields):
        return super().photo(*args, **{"review": "ok", "upload_status": "queued", **fields})

    def until(self, state, timeout=20):
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            status = self.tool.status()
            if status["state"] == state and (state != "waiting_user" or status["todo"] or status["question"] or
                                             "pripravená" in status["message"] or "Prihláste" in status["message"]):
                return status
            time.sleep(.05)
        raise AssertionError(f"Čakal sa stav {state}: {self.tool.status()['state']} · {self.tool.status()['log']}")

    def start(self, **kw):
        self.assertTrue(self.tool.command("start", **kw))

    def test_provisional_plate_is_filled_and_choices_are_remembered(self):
        pid = self.photo("CA09901", make="Subaru", model="Forester", plate_rows=2)
        seen = {}

        def review(page):
            seen["panel"] = page.evaluate("document.getElementById('plates-tool-panel').shadowRoot.textContent")
            seen["todo"] = self.tool.status()["todo"]
            page.evaluate(SUBMIT)
        self.user = [review]
        self.start()
        self.until("idle")
        path, sent = self.gallery.received[0]
        self.assertEqual(path, "/sk/add")
        self.assertEqual({k: sent[k] for k in ("ctype", "fon", "let1", "nomerpl", "markaavto", "modgen")},
                         {"ctype": "20", "fon": "4", "let1": "CA", "nomerpl": "09901", "markaavto": "85", "modgen": "5000"})
        self.assertIn("CA 09901", seen["panel"])
        self.assertTrue(any("Provisional" in t for t in seen["todo"]))
        row = db.get(pid)
        self.assertEqual(row["upload_status"], "done")
        self.assertTrue(row["upload_url"].endswith(self.gallery.last))
        self.assertEqual(row["generation"], "4th gen (SJ), 2012–2018")
        # Druhá značka rovnakého tvaru už overenie typu ani vzhľadu nepýta.
        self.photo("CB12345", make="Subaru", model="Forester", plate_rows=2)
        self.user = [review]
        self.start()
        self.until("idle")
        self.assertEqual(seen["todo"], [])
        self.assertEqual(self.gallery.received[1][1]["nomerpl"], "12345")

    def test_plate_types_and_countries(self):
        cases = [("KK418BH", "SK", {}, {"ctype": "1", "fon": "1", "digit": "418", "let2": "BH"}),
                 ("AA602BZ", "SK", {}, {"ctype": "1", "fon": "11", "digit": "602", "let2": "BZ"}),
                 ("ZVL4IAM", "SK", {}, {"ctype": "9", "let2": "ZV", "nomerpl": "L4IAM"}),
                 ("EL123AB", "SK", {}, {"ctype": "12", "digit": "123", "let2": "AB"}),
                 ("BAVA123", "SK", {}, {"ctype": "3", "let1": "VA", "digit": "123"}),
                 ("1AB0234", "CZ", {}, {"b1": "1", "region": "10", "b2": "B", "digit1": "0234"}),
                 ("VD967655", "CH", {}, {"region": "22", "digit": "967655"}),
                 ("BMA1234", "DE", {"plate_text": "B MA 1234"}, {"region": "1", "let1": "MA", "digit": "1234"}),
                 ("7ABC123", "US", {"plate_region": "California"}, {"region": "5", "nomer": "7ABC123"}),
                 ("12345", "AE", {}, {"nomer": "12345"}), ("G1234A", "GI", {}, {"nomer": "G1234A"})]
        for plate, country, fields, expected in cases:
            with self.subTest(plate=plate):
                self.photo(plate, country, **fields)
                self.user = [SUBMIT]
                self.start()
                self.until("idle")
                path, sent = self.gallery.received[-1]
                self.assertEqual(path, f"/{country.lower()}/add")
                self.assertEqual({k: sent.get(k) for k in expected}, expected)

    def test_vehicle_names_of_the_site(self):
        self.photo("KK418BH", make="Mercedes-Benz", model="E-Class")
        self.photo("KK419BH", make="Fiat", model="500")
        todos = []

        def review(page):
            todos.append(self.tool.status()["todo"])
            page.evaluate(SUBMIT)
        self.user = [review, review]
        self.start()
        self.until("idle")
        self.assertEqual([r[1]["model"] for r in self.gallery.received], ["83001", "81000"])
        self.assertEqual(todos[0], ["vyberte generáciu vozidla"])

    def test_unknown_page_after_upload_asks_only_once(self):
        self.gallery.landing = "done"
        first, second = self.photo("KK418BH"), self.photo("KK419BH")
        self.user = [SUBMIT]
        self.start()
        status = self.until("waiting_user")
        while not status["question"]:
            status = self.until("waiting_user")
        self.assertEqual(status["question"]["id"], first)
        self.assertEqual(status["question"]["title"], "Thank you")
        self.user = [SUBMIT]
        self.assertTrue(self.tool.command("answer", done=True))
        self.until("idle")
        self.assertEqual([db.get(i)["upload_status"] for i in (first, second)], ["done", "done"])
        self.assertEqual(len(self.gallery.received), 2)
        self.assertEqual([r["kind"] for r in learning.overview() if r["kind"] == "success"], ["success"])

    def test_answer_in_the_page_and_link_to_the_photo(self):
        self.gallery.landing, self.gallery.links = "done", True
        pid = self.photo("ZVL4IAM")
        self.user = [SUBMIT]
        self.start()
        self.until("idle")
        # Nový odkaz s rovnakou ŠPZ je jednoznačný dôkaz, netreba sa pýtať.
        self.assertTrue(db.get(pid)["upload_url"].endswith(self.gallery.last))
        self.gallery.links = False
        pid = self.photo("ZVL4IAN")
        self.user = [SUBMIT]
        self.reply = ["document.getElementById('plates-tool-panel').shadowRoot.querySelector('button.main').click()"]
        self.start()
        self.until("idle")
        self.assertEqual(db.get(pid)["upload_status"], "done")

    def test_closing_or_leaving_the_form_does_not_count_as_upload(self):
        pid = self.photo("KK418BH")
        for step in (lambda page: page.close(), lambda page: page.goto(self.gallery.url + "/sk/nomer1")):
            self.user = [step]
            self.start() if self.tool.state != "paused" else self.assertTrue(self.tool.command("resume"))
            status = self.until("paused")
            self.assertIn("ostala v poradí", status["message"])
            self.assertEqual(db.get(pid)["upload_status"], "queued")
        self.assertEqual(self.gallery.received, [])
        self.assertEqual(status["day"], 0)

    def test_questions_of_the_page_are_left_to_the_user(self):
        self.gallery.extra = """<script>addform.addEventListener('submit', e => {
            if (!confirm('Upload this photo?')) e.preventDefault(); });</script>"""
        pid = self.photo("KK418BH")
        self.user = [SUBMIT]
        original, shown = self.tool._wait, []

        def wait(page, ms=500):
            original(page, ms)
            if self.tool._dialog:  # Používateľ klikne v okne na OK.
                shown.append(self.tool._dialog.message)
                self.tool._dialog.accept()
                original(page, 200)
        self.tool._wait = wait
        self.start()
        self.until("idle")
        self.assertEqual(shown, ["Upload this photo?"])
        self.assertEqual(db.get(pid)["upload_status"], "done")

    def test_error_of_the_site_is_shown_and_photo_can_be_retried(self):
        self.gallery.landing = "error"
        pid = self.photo("KK418BH")
        self.user = [SUBMIT]
        self.start()
        self.assertIn("Photo is too small", self.until("paused")["message"])
        self.assertEqual(db.get(pid)["upload_status"], "failed")

    def test_login_is_requested_and_upload_continues(self):
        self.gallery.signed_in = False
        pid = self.photo("KK418BH")
        self.user = [lambda page: page.locator("button[type=submit]").click(), SUBMIT]
        self.start()
        self.until("idle")
        self.assertEqual(db.get(pid)["upload_status"], "done")

    def test_known_gallery_opens_directly(self):
        for plate in ("KK418BH", "KK419BH"):
            self.photo(plate)
        self.user = [SUBMIT, SUBMIT]
        self.start()
        self.until("idle")
        opened = [path for method, path in self.gallery.requests if path.endswith("/add") and method == "GET"]
        self.assertEqual(opened, ["/add", "/sk/add", "/sk/add"])

    def test_automatic_mode_sends_only_complete_forms(self):
        cfg.data["upload"].update(auto_submit=True, auto_accepted="2027-01-01")
        good, vanity = self.photo("KK418BH"), self.photo("ZVL4IAM")
        self.start()
        status = self.until("waiting_user")
        self.assertEqual((db.get(good)["upload_status"], status["current_id"]), ("done", vanity))
        self.assertTrue(any("Vanity" in t for t in status["todo"]))
        self.assertTrue(self.tool.command("stop"))
        self.until("idle")
        self.assertEqual(db.get(vanity)["upload_status"], "queued")
        self.assertEqual(len(self.gallery.received), 1)

    def test_sent_copy_is_cropped_and_original_untouched(self):
        pid = self.photo("KK418BH", size=(900, 1200))
        source = Path(db.get(pid)["src_path"])
        before = source.read_bytes()
        self.user = [SUBMIT]
        self.start()
        self.until("idle")
        (self.root / "sent.jpg").write_bytes(self.gallery.received[0][1]["filename"])
        with Image.open(self.root / "sent.jpg") as image:
            self.assertEqual(image.size, (900, 900))
        self.assertEqual(source.read_bytes(), before)

    def test_photo_breaking_the_rules_is_not_opened_on_the_site(self):
        pid = self.photo("KK418BH", watermark="Bazoš")
        self.start()
        self.assertIn("Vodoznak", self.until("paused")["message"])
        self.assertEqual(self.gallery.requests, [])
        self.assertEqual(db.get(pid)["upload_status"], "failed")

    def test_date_and_place_missing_in_the_file(self):
        self.gallery.extra = """<script>document.querySelector('[placeholder=Year]').parentElement.hidden = false;</script>"""
        cfg["photo"]["embed_details"] = False
        self.photo("KK418BH", lat=None, lon=None, gps_src=None, date_src="manual", taken_at="2026-03-08T10:00:00")
        self.photo("KK419BH", date_src="file", place=None, loc_country=None, lat=None, lon=None, gps_src=None)
        self.photo("KK420BH", lat=None, lon=None, gps_src=None, taken_at="2026-06-01T10:00:00")
        seen = []

        def review(page):
            values = page.locator("#addform input[placeholder]:visible").evaluate_all("els => els.map(e => e.value)")
            seen.append((values[1:], page.locator("[name=dop]").input_value(), self.tool.status()["todo"]))
            cfg["upload"]["place_in_description"] = len(seen) < 2
            page.evaluate(SUBMIT)
        self.user = [review] * 3
        self.start()
        self.until("idle", 40)
        self.assertEqual(seen[0][:2], (["2026", "03", "08", ""], "Trnava, Slovakia"))
        self.assertFalse([t for t in seen[0][2] if "miesto" in t])  # Pravidlám webu stačí miesto v popise.
        # Dátum zo súboru nie je spoľahlivý, preto sa do formulára nepíše. Chýbajúce miesto pripomenie.
        self.assertEqual(seen[1][:2], (["", "", "", ""], ""))
        self.assertIn("doplňte miesto fotenia", seen[1][2])
        # Bez dopĺňania do popisu sa vyplní samostatné pole a výber z ponuky webu zostane na používateľovi.
        self.assertEqual(seen[2][:2], (["2026", "06", "01", "Trnava"], ""))
        self.assertIn("vyberte miesto fotenia Trnava", seen[2][2])

    def test_file_is_named_by_the_plate_and_own_description_is_sent(self):
        self.photo("1AB0234", "CZ", description="Prvý kus na Slovensku", region="Trnava Region")
        self.photo("KK419BH", description="Zraz v Trnava, ulica pri stanici.")
        self.photo("KK420BH", description=None)
        names, texts = [], []

        def review(page):
            names.append(page.evaluate("document.querySelector('#filename').files[0].name"))
            texts.append(page.locator("[name=dop]").input_value())
            page.evaluate(SUBMIT)
        self.user = [review] * 3
        self.start()
        self.until("idle", 40)
        self.assertEqual(names, ["1AB0234.jpg", "KK419BH.jpg", "KK420BH.jpg"])
        self.assertEqual(texts, ["Prvý kus na Slovensku. Trnava, Trnava Region, Slovakia", "Zraz v Trnava, ulica pri stanici.",
                                 "Trnava, Slovakia"])
        self.assertEqual(self.gallery.received[0][1]["dop"], texts[0])

    def test_uploading_continues_while_other_photos_are_recognized(self):
        cfg["upload"].update(auto_submit=True, auto_accepted="2027-01-01")
        first, second, late = self.photo("KK418BH"), self.photo("KK419BH"), self.photo("KK420BH", review="pending", upload_status="none")
        job = Job("čítanie")
        job.pending = {second}
        with patch.object(jobs, "current", job):
            self.start()
            self.assertIn("Čakám na ďalšie", self.until("waiting_rate")["message"])
            self.assertEqual([db.get(i)["upload_status"] for i in (first, second)], ["done", "queued"])
            db.update(late, review="ok", upload_status="queued", dup_of=first, dup_kind="same_plate")
            job.pending = set()
            deadline = time.monotonic() + 20
            while db.stats()["uploaded"] < 3 and time.monotonic() < deadline:
                time.sleep(.05)
            self.assertTrue(self.tool.busy())  # Kým beží rozpoznávanie, môžu pribudnúť ďalšie.
            job.state = "done"
            self.assertIn("Nahrané fotky: 3", self.until("idle")["message"])

    def test_user_corrections_on_the_site_are_saved(self):
        pid = self.photo("KK418BH", tags=["taxicab"])

        def correct(page):
            page.evaluate("""() => { digit.value = '419';
                const box = document.getElementById('CheckBox66'); box.click(); }""")
            page.locator("#modgen").select_option(label="2nd gen (A5/1Z3), 2004–2013")
            page.wait_for_timeout(900)
            page.evaluate(SUBMIT)
        self.user = [correct]
        self.start()
        self.until("idle")
        row = db.get(pid)
        self.assertEqual((row["plate"], row["generation"]), ("KK419BH", "2nd gen (A5/1Z3), 2004–2013"))
        self.assertEqual(json.loads(row["tags"]), ["taxicab", "roof box"])


if __name__ == "__main__":
    unittest.main()
