"""Celé rozhranie v prehliadači: pridanie fotiek, kontrola, úpravy, knižnica, nastavenia a nahratie do miestnej náhrady webu.

Spustenie: uv run python tests/ui_smoke_test.py [--slow] [priečinok pre snímky]
S --slow prichádzajú odpovede servera s náhodným oneskorením, čo odhalí chyby v poradí udalostí.
Používa dočasné údaje a napodobené modely. Nič neodosiela na internet.
"""
import base64
import json
import os
import shutil
import sys
import tempfile
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Cesta ku konfigurácii sa číta pri importe. Skutočné nastavenia používateľa test nesmie ani otvoriť.
ROOT = Path(tempfile.mkdtemp(prefix="plates-ui-"))
os.environ["PLATESMANIA_CONFIG"] = str(ROOT / "config.json")
from helpers import LocalServer, picture

from gallery import Gallery
from playwright.sync_api import expect, sync_playwright

PLATES = {1200: "KK418BH", 1204: "ZVL4IAM", 1208: "CA09901", 1212: "BA123AB", 1216: "1AB0234",
          1220: "BA124AB", 1224: "BA125AB", 1228: "BA126AB"}
DROP = """files => {
  const data = new DataTransfer();
  for (const [name, content] of files) {
    const bytes = Uint8Array.from(atob(content), c => c.charCodeAt(0));
    data.items.add(new File([bytes], name, {type: 'image/jpeg', lastModified: 1777716000000}));
  }
  for (const type of ['dragenter', 'dragover', 'drop']) document.body.dispatchEvent(new DragEvent(type, {dataTransfer: data, bubbles: true, cancelable: true}));
}"""


def read_plate(pixels, **_):
    text = PLATES.get(pixels.shape[1], "")
    sure = text != "ZVL4IAM"
    return [{"text": text, "conf": .99 if sure else .7, "region": "Czech Republic" if text.startswith("1") else "Slovakia", "region_conf": .97,
             "regions": {"CZ" if text.startswith("1") else "SK": .97}, "chars": [], "rows": 2 if text.startswith("CA") else 1, "votes": 3,
             "det_conf": .95, "area": 9000, "bbox": [.4, .55, .6, .6]}] if text else []


def read_car(image, *_, **__):
    found = {"make": "Škoda", "model": "Octavia", "confidence": .97, "alternatives": []}
    return found if image.width != 1208 else {"make": "", "model": "", "confidence": 0, "alternatives": [
        {"make": "Subaru", "model": "Forester", "confidence": .5}, {"make": "Subaru", "model": "XV", "confidence": .3}]}


SLOW = """const fast = window.fetch.bind(window);
window.fetch = (...request) => new Promise(done => setTimeout(done, Math.random() * 400)).then(() => fast(...request));"""


class Walk:
    def __init__(self, page, url, out, gallery):
        self.page, self.url, self.out, self.gallery = page, url, out, gallery
        self.errors = []
        page.set_default_timeout(8000)
        page.on("pageerror", lambda e: self.errors.append(str(e)))
        page.on("console", lambda m: m.type == "error" and self.errors.append(m.text))
        page.on("dialog", lambda d: self.errors.append("Okno prehliadača: " + d.message))

    def photo(self, pid):
        return self.page.request.get(f"{self.url}/api/photos/{pid}").json()

    def find(self, plate):
        rows = self.page.request.get(f"{self.url}/api/photos?q={plate}").json()["rows"]
        assert len(rows) == 1, (plate, rows)
        return rows[0]

    def shot(self, name):
        if self.out:
            self.page.screenshot(path=self.out / f"{name}.png")

    def queue(self, view, number):
        expect(self.page.locator(f"#queues [data-view={view}] b")).to_have_text(str(number) if number else "")

    def toast(self, text, timeout=15000):
        expect(self.page.locator("#toasts")).to_contain_text(text, timeout=timeout)

    # ---------- kroky ----------
    def add_photos(self, files):
        page = self.page
        page.goto(self.url)
        expect(page.locator("#blank h2")).to_contain_text("Potiahnite sem")
        self.shot("1-začiatok")
        page.evaluate(DROP, [[f.name, base64.b64encode(f.read_bytes()).decode()] for f in files])
        self.toast("Rozpoznané 5")
        self.queue("ready", 2)  # KK418BH a BA123AB sú úplne isté.
        self.queue("todo", 3)
        expect(page.locator("#toasts button", has_text="Nahrať 2 fotky")).to_be_visible()
        assert self.find("KK418BH")["src_path"].endswith("a1.jpg") and self.photo(1)["review"] == "ok"

    def check_uncertain_plate(self):
        page = self.page
        page.click("[data-view=todo]")
        expect(page.locator("#f_plate")).to_have_value("ZV L4IAM")
        expect(page.locator("#checks")).to_contain_text("Overte čítanie ŠPZ")
        expect(page.locator("#band")).to_have_text("SK")
        self.shot("2-kontrola")
        pid = self.find("ZVL4IAM")["id"]
        # Text napísaný skôr, než sa po kliknutí načíta poradie, sa nesmie stratiť.
        page.evaluate("""() => {
          const real = window.fetch;
          window.fetch = (url, ...rest) => String(url).includes('/api/strip') ? new Promise(r => setTimeout(r, 400)).then(() => real(url, ...rest)) : real(url, ...rest);
          window.normalSpeed = () => { window.fetch = real; };
        }""")
        page.click("[data-view=todo]")
        page.fill("#f_plate", "zv l4ian")
        page.keyboard.press("Control+Enter")  # Rozpísané pole sa pred schválením uloží.
        self.toast("Schválená ZV L4IAN")
        row = self.photo(pid)
        assert (row["plate"], row["review"], row["upload_status"]) == ("ZVL4IAN", "ok", "queued"), row
        expect(page.locator("#f_plate")).to_have_value("CA 09901")
        page.click("#toasts button:has-text('Vrátiť späť')")
        expect(page.locator("#f_plate")).to_have_value("ZV L4IAN")
        assert self.photo(pid)["review"] == "pending"
        page.click("#approve")
        expect(page.locator("#f_plate")).to_have_value("CA 09901")
        page.evaluate("normalSpeed()")

    def refresh_while_working(self):
        """Stav sa pri rozpoznávaní mení stále. Tlačidlá pod myšou ani rozpísaný text sa pritom nesmú vymeniť."""
        page = self.page
        change = """async () => {
          const core = await import('/ui/core.js'), s = core.app.status;
          core.emit('status', {...s, stats: {...s.stats, total: s.stats.total + 1}});
        }"""
        buttons = "[...document.querySelectorAll('#checks button, #strip button')]"
        assert page.evaluate(f"{buttons}.map(b => b.mark = true).length") > 3
        with page.expect_response(lambda r: "/api/photos/" in r.url and "/image" not in r.url):
            page.evaluate(change)
        page.wait_for_timeout(200)
        assert page.evaluate(f"{buttons}.every(b => b.mark)"), "Obnovenie stavu vymenilo nezmenené tlačidlá."
        page.locator("#f_model").press_sequentially("Forest")
        page.evaluate(change)
        page.wait_for_timeout(300)
        expect(page.locator("#f_model")).to_have_value("Forest")
        page.fill("#f_model", "")
        page.keyboard.press("Tab")

    def complete_photo(self):
        page = self.page
        pid = self.find("CA09901")["id"]
        expect(page.locator("#checks")).to_contain_text("Doplňte výrobcu a model")
        page.click("#carHints button:has-text('Subaru Forester')")
        expect(page.locator("#f_make")).to_have_value("Subaru")
        page.fill("#f_place", "hlohov")
        page.keyboard.press("Enter")
        expect(page.locator("#f_place")).to_have_value("Hlohovec")
        expect(page.locator("#placeHints")).to_contain_text("Slovensko")
        self.toast("Z rovnakého dňa bez miesta")
        page.click("#toasts button:has-text('Použiť Hlohovec')")
        self.toast("Miesto doplnené")
        row = self.photo(pid)
        assert row["gps_src"] == "manual" and abs(row["lat"] - 48.43) < .05 and self.find("1AB0234")["place"] == "Hlohovec"
        page.click("#more summary")
        page.select_option("#tags select", "vinyl wrapping")
        expect(page.locator("#moreInfo")).to_contain_text("polep")
        expect(page.locator("#checks")).to_contain_text("Fotka je pripravená")
        # Zmena výrobcu zahodí model, ktorý k nemu nepatrí.
        page.fill("#f_make", "Škoda")
        page.keyboard.press("Tab")
        expect(page.locator("#f_model")).to_have_value("")
        page.fill("#f_make", "Subaru")
        page.fill("#f_model", "Forester")
        page.keyboard.press("Enter")
        expect(page.locator("#checks")).to_contain_text("Fotka je pripravená")

    def edit_picture(self):
        page = self.page
        pid = self.find("CA09901")["id"]
        page.click("#cropEdit")
        page.click("#ratios button:has-text('1:1')")
        expect(page.locator("#ratios [aria-pressed=true]")).to_have_text("1:1")
        handle = page.locator("#cropBox [data-h=se]").bounding_box()
        x, y = handle["x"] + 17, handle["y"] + 17
        page.mouse.move(x, y)
        page.mouse.down()
        page.mouse.move(x - 60, y - 60, steps=4)
        page.mouse.up()
        page.wait_for_function("id => fetch('/api/photos/' + id).then(r => r.json()).then(p => p.crop_view.mode === 'manual' && p.final[0] < 880)", arg=pid)
        final = self.photo(pid)["final"]
        assert final[0] == final[1] >= 640, final
        self.shot("3-orez")
        page.click("#cropAuto")
        page.click("#cropDone")
        expect(page.locator("#viewTools")).to_be_visible()
        page.click("#blurEdit")
        area = page.locator("#stage").bounding_box()
        page.mouse.move(area["x"] + 40, area["y"] + 40)
        page.mouse.down()
        page.mouse.move(area["x"] + 120, area["y"] + 110, steps=4)
        page.mouse.up()
        expect(page.locator("#blurs > div")).to_have_count(1)
        page.keyboard.press("Escape")
        page.wait_for_function("id => fetch('/api/photos/' + id).then(r => r.json()).then(p => p.blur.length === 1)", arg=pid)
        page.click("#photo")
        expect(page.locator("#zoom")).to_be_visible()
        page.keyboard.press("Escape")
        page.keyboard.press("ArrowRight")
        expect(page.locator("#f_plate")).to_have_value("1AB 0234")
        page.keyboard.press("ArrowLeft")
        expect(page.locator("#f_plate")).to_have_value("CA 09901")

    def library(self):
        page = self.page
        page.click("#tabs a:has-text('Knižnica')")
        cards = page.locator("#grid article")
        expect(cards).to_have_count(5)
        self.shot("4-knižnica")
        page.fill("#libSearch", "1ab0234")
        expect(cards).to_have_count(1)
        cards.first.locator("input").check()
        page.click("#selEdit")
        dialog = page.locator("dialog.ask")
        dialog.locator("[name=generation]").fill("3rd gen")
        dialog.locator("button:has-text('Uložiť zmeny')").click()
        self.toast("Upravené fotky: 1")
        assert self.find("1AB0234")["generation"] == "3rd gen"
        page.fill("#libSearch", "")
        expect(cards).to_have_count(5)
        cards.first.locator("input").click()
        cards.last.locator("input").click(modifiers=["Shift"])
        expect(page.locator("#selCount")).to_have_text("Vybrané: 5")
        page.keyboard.press("Escape")
        expect(page.locator("#selection")).to_be_hidden()
        page.click("#approveSure")
        self.toast("Schválené fotky: 2")
        # Kliknutie na fotku ju otvorí v Pracovni.
        cards.locator("a", has_text="pripravená").first.click()
        expect(page.locator("#notice")).to_contain_text("čaká na nahratie")
        self.queue("todo", 0)
        self.queue("ready", 5)

    def settings(self):
        page = self.page
        config = lambda: page.request.get(self.url + "/api/config").json()  # noqa: E731
        page.click("#tabs a:has-text('Nastavenia')")
        page.uncheck("[data-cfg='photo.blur_faces']")
        expect(page.locator("#saved")).to_have_text("Uložené")
        assert config()["photo"]["blur_faces"] is False
        page.check("[data-cfg='photo.blur_faces']")
        expect(page.locator("#saved")).to_have_text("Uložené")
        # Uloženie jedného poľa neprepíše text, ktorý sa práve píše do druhého.
        url = page.locator("[data-cfg='lmstudio.url']")
        before = url.input_value()
        url.press("End")
        url.press_sequentially("/skuska")
        page.evaluate("async () => { const core = await import('/ui/core.js'); core.emit('config', core.app.cfg); }")
        expect(url).to_have_value(before + "/skuska")
        url.fill(before)
        page.click("#tabs a:has-text('Nahrávanie')")
        # Automatické odosielanie sa nedá zapnúť bez potvrdenia rizika.
        page.check("[name=mode][value=auto]")
        dialog = page.locator("dialog.ask")
        expect(dialog).to_contain_text("11a")
        expect(dialog.locator("button:has-text('Zapnúť')")).to_be_disabled()
        self.shot("5-riziko")
        dialog.locator("button:has-text('Zrušiť')").click()
        expect(page.locator("[name=mode][value=manual]")).to_be_checked()
        assert config()["upload"]["auto_submit"] is False and not config()["upload"]["auto_accepted"]

    def upload(self):
        page = self.page
        page.click("#tabs a:has-text('Pracovňa')")
        page.click("#uploadReady")
        panel = page.locator("#pracovna [data-upload-panel]")
        expect(panel).to_contain_text("Nahrala sa fotka KK 418BH?", timeout=25000)
        self.shot("6-otázka")
        panel.locator("button:has-text('Áno, nahrala sa')").click()
        # Ďalšie fotky rozpozná už bez otázky a formuláre otvára sám.
        self.toast("Hotovo. Nahrané fotky: 5.", 60000)
        self.queue("uploaded", 5)
        self.queue("ready", 0)
        expect(panel).to_be_hidden()
        assert len(self.gallery.received) == 5
        sent = {data["ctype"] + data.get("region", "") + data.get("nomerpl", ""): path for path, data in self.gallery.received}
        assert sent["2009901"] == "/sk/add" and sent["9L4IAN"] == "/sk/add" and "/cz/add" in sent.values(), sent
        page.click("[data-view=uploaded]")
        expect(page.locator("#notice")).to_contain_text("Nahraná")
        self.shot("7-nahrané")

    def folder_without_gps(self):
        """Archív z fotoaparátu bez GPS: miesto naraz, vlastný popis a názvy súborov podľa ŠPZ."""
        page, archive = self.page, ROOT / "archív"
        page.route("**/api/pick-folder", lambda r: r.fulfill(json={"folder": str(archive)}))
        page.click("#addMenu summary")
        page.click("#addFolder")
        dialog = page.locator("dialog.ask")
        expect(dialog.locator("h2")).to_have_text("Pridať 3 fotky?")
        places = dialog.locator(".group input")
        expect(places).to_have_count(2)
        assert [i.input_value() for i in places.all()] == ["Vienna", ""]
        self.shot("8-priečinok")
        page.keyboard.press("Enter")  # Enter potvrdí, nezruší.
        self.toast("Rozpoznané 3")
        self.queue("ready", 1)  # Fotka z Viedne má miesto, ostatné dve naň čakajú.
        self.queue("todo", 2)
        expect(page.locator("#tips")).to_contain_text("Bez miesta: 2 fotky")
        page.click("#tips button:has-text('Doplniť naraz')")
        expect(dialog.locator(".group")).to_have_count(2)  # Dva dni v jednom priečinku.
        first = dialog.locator(".group input").first
        first.press_sequentially("trna")
        page.keyboard.press("Enter")
        expect(first).to_have_value("Trnava")
        second = dialog.locator(".group input").nth(1)
        expect(page.locator(".places")).to_have_count(0)
        second.click()
        expect(page.locator(".places li").first).to_contain_text("Trnava")  # Naposledy použité miesto.
        page.keyboard.press("ArrowDown")
        page.keyboard.press("Enter")
        self.shot("9-miesta")
        dialog.locator("button:has-text('Uložiť')").click()
        self.toast("Miesto doplnené: 2 fotky")
        expect(page.locator("#toasts button", has_text="Schváliť isté")).to_be_visible()
        expect(page.locator("#tips")).to_be_hidden()
        expect(page.locator("#f_place")).to_have_value("Trnava")
        page.fill("#f_description", "Zraz pri stanici")
        page.keyboard.press("Control+Enter")
        self.toast("Schválená BA 124AB")
        row = self.find("BA124AB")
        assert self.photo(row["id"])["details"] == "Zraz pri stanici. Trnava, Trnava Region, Slovakia", row
        expect(page.locator("#f_description")).to_be_focused()  # Popis ďalšej fotky sa dá písať hneď.
        expect(page.locator("#siteText")).to_have_text("Do formulára pôjde: Trnava, Trnava Region, Slovakia")
        page.click("#tabs a:has-text('Nástroje')")
        page.click("#renameFiles")
        dialog.locator("button:has-text('Premenovať')").click()
        self.toast("Premenované súbory: 7.")
        assert self.find("BA124AB")["src_path"].endswith("BA124AB.jpg") and (archive / "DCIM" / "BA124AB.jpg").is_file()
        page.click("#renameBack")
        self.toast("Vrátené názvy: 7.")
        assert self.find("BA124AB")["src_path"].endswith("DSC1.jpg")
        expect(page.locator("#renameBack")).to_be_hidden()

    def small_screen(self):
        page = self.page
        page.set_viewport_size({"width": 390, "height": 844})
        for name in ("pracovna", "kniznica", "nahravanie", "nastroje", "nastavenia"):
            page.goto(f"{self.url}/#{name}")
            page.wait_for_timeout(250)
            width = page.evaluate("document.documentElement.scrollWidth")
            assert width <= 390, (name, width)


def main():
    slow, rest = "--slow" in sys.argv, [a for a in sys.argv[1:] if a != "--slow"]
    out = Path(rest[0]) if rest else None
    if out:
        out.mkdir(parents=True, exist_ok=True)
    with ExitStack() as cleanup:
        cleanup.callback(shutil.rmtree, ROOT, ignore_errors=True)
        gallery = cleanup.enter_context(Gallery(landing="done"))
        (ROOT / "config.json").write_text(json.dumps({"config_version": 2, "data_dir": str(ROOT / "data"), "upload": {
            "base_url": gallery.url, "headless": True, "submit_timeout_s": 10}}), encoding="utf-8")
        from app.config import CONFIG_PATH, cfg

        cfg.load()
        if CONFIG_PATH != ROOT / "config.json" or cfg["upload"]["base_url"] != gallery.url:
            raise RuntimeError("Test vyžaduje samostatnú konfiguráciu a miestnu galériu.")
        from app import db, recognize, vehicle
        from app.uploader import uploader

        cleanup.enter_context(patch.object(vehicle, "status", return_value={"ready": True, "model": "Test", "device": "CPU"}))
        cleanup.enter_context(patch.object(vehicle, "predict", read_car))
        cleanup.enter_context(patch.object(recognize, "get_alpr"))
        cleanup.enter_context(patch.object(recognize, "detect_plates", read_plate))
        db.init()
        # Používateľ v okne webu klikne na Upload.
        click = "setTimeout(() => document.querySelector('#addform button[type=submit]')?.click(), 50)"
        cleanup.enter_context(patch.object(uploader, "_attention", lambda: uploader.question or uploader._page.evaluate(click)))
        files = []
        for i, width in enumerate(PLATES, 1):
            gps = (48.377, 17.587) if width in (1200, 1204, 1212) else None
            if i > 5:
                folder = "2026-05 Viedeň" if i == 8 else "DCIM"
                picture(ROOT / "archív" / folder / f"DSC{i - 5}.jpg", (width, width * 3 // 4), 40 + i, f"2026:05:1{i} 10:00:00")
                continue
            files.append(picture(ROOT / "výber" / f"a{i}.jpg", (width, width * 3 // 4), 40 + i, f"2026:05:02 1{i}:00:00", gps))
        server = cleanup.enter_context(LocalServer())
        cleanup.callback(uploader.shutdown)
        pw = cleanup.enter_context(sync_playwright())
        browser = pw.chromium.launch()
        cleanup.callback(browser.close)
        page = browser.new_page(viewport={"width": 1366, "height": 860}, locale="sk-SK")
        page.route("**/*", lambda r: r.continue_() if r.request.url.startswith(server.url) else r.abort())
        if slow:
            page.add_init_script(SLOW)
        walk = Walk(page, server.url, out, gallery)
        walk.add_photos(files)
        for step in (walk.check_uncertain_plate, walk.refresh_while_working, walk.complete_photo, walk.edit_picture, walk.library, walk.settings, walk.upload,
                     walk.folder_without_gps, walk.small_screen):
            step()
            print("OK –", step.__name__)
        assert not walk.errors, walk.errors
    print("OK – celé rozhranie")


if __name__ == "__main__":
    main()
