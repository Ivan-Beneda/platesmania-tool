"""Test nahrávania proti lokálnemu falošnému formuláru (nie proti PlatesMania).

Spustenie:  uv run python tests/uploader_mock_test.py
"""
import gc
import hashlib
import http.server
import re
import sys
import threading
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

FORM = """<!doctype html><html><head><title>Add photo</title></head><body>
<form method="post" action="/add" enctype="multipart/form-data">
 <label>Photo <input type="file" name="photo" id="photo"></label>
 <label>Country <select name="country"><option value="">-</option><option value="sk">Slovakia</option><option value="cz">Czech Republic</option></select></label>
 <label>Plate number <input name="nomer" id="nomer"></label>
 <label>Brand <select name="marka" id="marka" onchange="loadModels()"><option value="">-</option><option value="12">Skoda</option><option value="13">Volkswagen</option></select></label>
 <label>Model <select name="model" id="model"><option value="">-</option></select></label>
 <label>Date <input name="date_photo"></label>
 <button type="submit">Send</button>
</form>
<script>
function loadModels(){ const m=document.getElementById('model'); m.innerHTML='<option value="">-</option>';
 setTimeout(()=>{ if(document.getElementById('marka').value==='12'){ for(const [v,t] of [['1','Fabia'],['2','Citigo'],['3','Octavia']]) m.add(new Option(t,v)); } }, 700); }
</script></body></html>"""

RECEIVED = []


class H(http.server.BaseHTTPRequestHandler):
    def log_message(self, *a):
        pass

    def do_GET(self):
        body = self.server.form if self.path.startswith("/add") else "<html><title>ok</title><body>photo added</body></html>"
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(body.encode())

    def do_POST(self):
        n = int(self.headers.get("Content-Length", 0))
        data = self.rfile.read(n)
        if self.path == "/lookup":
            self.send_response(204)
            self.end_headers()
            return
        fields = dict(re.findall(rb'name="(\w+)"\r\n\r\n([^\r]*)\r\n', data))
        file = re.search(rb'filename="[^"]+"\r\nContent-Type: [^\r]+\r\n\r\n(.*?)\r\n--', data, re.S)
        has_file = bool(file and file[1].startswith(b"\xff\xd8") and file[1].endswith(b"\xff\xd9"))
        digest = hashlib.sha256(file[1]).hexdigest() if file else None
        RECEIVED.append({k.decode(): v.decode() for k, v in fields.items()} | {"file": has_file, "sha256": digest})
        self.send_response(303)
        self.send_header("Location", self.server.location)
        self.end_headers()


def wait_state(uploader, state, timeout=18):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        status = uploader.status()
        if status["state"] == state:
            return status
        time.sleep(0.1)
    raise AssertionError(f"Čakal sa stav {state}. Protokol: {uploader.status()['log']}")


def check_dynamic_form(base_url, photo):
    from playwright.sync_api import sync_playwright
    from app.uploader import Uploader
    from app.values import photo_values

    html = """<input placeholder="Year" id="unrelated">
    <form method="post"><input type="file" id="filename"><select id="ctype"><option>1</option></select>
    <input id="b1"><select id="region"><option>A</option></select><input id="b2"><input id="digit1">
    <select name="markaavto" onchange="setTimeout(() => {
        model.hidden = false; model.add(new Option('500', '9')); }, 180)">
        <option value="">-</option><option value="1">Fiat</option></select>
    <select id="model" name="model" hidden><option value="">-</option>
        <option value="500">Panda</option></select>
    <input placeholder="Year"><input placeholder="Month"><input placeholder="Day">
    <input placeholder="Photo location"><button type="submit">Send</button></form>"""
    tool = Uploader()
    data = photo_values(dict(plate_country="CZ", plate="1AB1234", make="Fiat", model="500",
                             date_src="manual", taken_at="2026-03-08", place="Praha", file=str(photo)))
    with sync_playwright() as pw:
        browser = pw.chromium.launch(headless=True)
        page = browser.new_page()
        requests = []
        page.on("request", lambda r: requests.append(r.method))
        page.route("**/*", lambda route: route.fulfill(content_type="text/html", body=html))
        page.goto(base_url + "/cz/add")
        warnings = tool._fill(page, data, trial=True)
        assert page.locator("#model").input_value() == "9"
        assert not tool._select(page.locator("#model"), ["9"], {"key": "model", "wait_options_ms": 0})
        assert page.locator("#unrelated").input_value() == ""
        assert len(warnings) == 1 and "miesto" in warnings[0]
        form = page.locator("form")
        assert form.locator("input[placeholder]").evaluate_all("els => els.map(el => el.value)") == [
            "2026", "03", "08", "Praha"]
        year = form.locator('[placeholder="Year"]')
        year.fill("")
        assert not tool._photo_date(page, form, data | {"date_src": "file"}, "08.03.2026")
        assert year.input_value() == ""
        assert not tool._photo_date(page, form, data | {"date_src": "exif"}, "08.03.2026")
        assert year.input_value() == "2026"
        year.fill("2025")
        assert tool._photo_date(page, form, data, "08.03.2026")
        assert year.input_value() == "2025" and requests == ["GET"]
        browser.close()


def check_batch(uploader, db, up, srv, folder):
    from PIL import Image

    def add(n, *, marker=True, ext="jpg"):
        src = Path(folder) / f"photo-{n}.{ext}"
        Image.new("RGB", (800, 600), (20 * n, 25, 30)).save(src)
        digest = hashlib.sha256(src.read_bytes()).hexdigest()
        db.x("""INSERT INTO photos(src_path, stage, plate, plate_country, make, model, sha256,
                review, upload_status, upload_error, out_path)
                VALUES (?, 'analyzed', ?, 'SK', 'Škoda', 'Citigo', ?, 'ok', 'queued', ?, ?)""",
             (str(src), f"AA{n:03}BB", digest, db.BATCH_MARKER if marker else None, str(stale)))
        return db.q1("SELECT * FROM photos WHERE src_path=?", (str(src),))

    assert uploader.command("stop")
    assert not uploader.batch_active()
    uploader._attention = lambda: None
    up.update(auto_submit=False, max_per_hour=30, min_interval_s=0, success_url_regex="")
    srv.location = "/sk/nomer1010"
    initial = len(RECEIVED)
    stale = Path(folder) / "stale.jpg"
    unrelated = add(1, marker=False)
    changed_src, changed_fields, invalid, valid = [add(i) for i in range(2, 6)]
    reset = add(9)
    Image.new("RGB", (800, 600), "red").save(stale)
    Path(changed_src["src_path"]).write_bytes(stale.read_bytes())
    db.update(changed_fields["id"], model="Fabia")
    srv.form = FORM.replace("</form>", """<input name="mandatory" id="mandatory">
        <script>nomer.addEventListener("input", () => mandatory.required = nomer.value === "AA004BB");
          model.onchange = () => { if (nomer.value === "AA009BB") nomer.value = "AA099BB"; };
        </script></form>""")
    assert not uploader.command("batch", batch_rows=[])
    assert not uploader.command("batch", batch_rows=[valid, valid])
    assert uploader.command("batch", batch_rows=[changed_src, changed_fields, invalid, reset, valid])
    assert uploader.batch_active() and uploader.status()["auto_submit"] and not up["auto_submit"]
    result = wait_state(uploader, "idle", timeout=30)["batch"]
    assert result["total"] == 5 and result["remaining"] == 0 and result["done"] == 1, result
    assert not result["active"] and not result["stopped"] and not uploader.status()["auto_submit"]
    assert result["review_ids"] == [r["id"] for r in (changed_src, changed_fields, invalid, reset)], result
    assert "plate" in db.get(reset["id"])["upload_error"]
    for pid in result["review_ids"]:
        row = db.get(pid)
        assert row["review"] == "pending" and row["upload_status"] == "none" and row["upload_error"]
    assert len(RECEIVED) == initial + 1 and RECEIVED[-1]["sha256"] == valid["sha256"]
    assert db.get(unrelated["id"]) == unrelated

    # Prerušená dávka pri ručnom overení pokračuje len v pôvodnom výbere.
    pending = add(6, ext="png")
    srv.form = FORM.replace("</form>", '<div class="h-captcha"></div></form>')
    assert uploader.command("batch", batch_rows=[pending])
    wait_state(uploader, "waiting_user")
    assert uploader.command("pause")
    paused = wait_state(uploader, "paused")["batch"]
    assert paused["active"] and paused["paused"] and paused["remaining"] == 1
    assert db.get(pending["id"]) == pending
    assert not uploader.command("start") and not uploader.command("resume", manual_id=unrelated["id"])
    srv.form = FORM
    assert uploader.command("resume")
    assert wait_state(uploader, "idle")["batch"]["done"] == 1
    assert len(RECEIVED) == initial + 2 and RECEIVED[-1]["nomer"] == pending["plate"] and RECEIVED[-1]["file"]

    # Po nejasnej odpovedi sa už odoslaná položka nikdy neopakuje.
    uncertain = add(7)
    srv.location = "/unknown"
    assert uploader.command("batch", batch_rows=[uncertain])
    result = wait_state(uploader, "idle")["batch"]
    assert result["check_ids"] == [uncertain["id"]] and db.get(uncertain["id"])["upload_status"] == "check"
    assert not uploader.command("resume") and len(RECEIVED) == initial + 3
    assert uploader.command("batch", batch_rows=[uncertain])
    assert wait_state(uploader, "idle")["batch"]["check"] == 1 and len(RECEIVED) == initial + 3

    # Po zastavení nesmie bežná fronta prevziať zvyšok dávky.
    up["max_per_hour"] = 1
    stopped = add(8)
    assert uploader.command("batch", batch_rows=[stopped])
    wait_state(uploader, "waiting_rate")
    assert uploader.command("pause")
    wait_state(uploader, "paused")
    assert uploader.command("stop")
    result = wait_state(uploader, "idle")["batch"]
    assert not result["active"] and result["stopped"] and result["review_ids"] == [stopped["id"]]
    assert db.get(stopped["id"])["upload_status"] == "none"
    assert db.get(unrelated["id"]) == unrelated and len(RECEIVED) == initial + 3


def main():
    from copy import deepcopy
    from tempfile import TemporaryDirectory
    from PIL import Image
    from app.config import DEFAULTS, cfg

    with TemporaryDirectory() as tmp, http.server.ThreadingHTTPServer(("127.0.0.1", 0), H) as srv:
        # Pred importom nahrávača nastavíme vlastnú databázu aj profil prehliadača.
        cfg.data = deepcopy(DEFAULTS)
        cfg.data["data_dir"] = tmp
        up = cfg.data["upload"]
        up.update(base_url=f"http://127.0.0.1:{srv.server_port}", auto_submit=True,
                  min_interval_s=0, headless=True, submit_timeout_s=2)
        for field in up["fields"]:
            field["wait_after_ms"] = 20
        from app import db
        from app.uploader import uploader

        srv.location = "/sk/nomer1001"
        srv.form = FORM.replace("<body>", '<body><form action="/search"><button type="submit">Search</button></form>')
        threading.Thread(target=srv.serve_forever, daemon=True).start()
        db.init()
        uploader._attention = lambda: None
        try:
            assert uploader.command("start")
            status = wait_state(uploader, "idle")
            assert "Zatiaľ nič nečaká" in status["message"] and not status["browser_open"]

            img = Path(tmp) / "photo.jpg"
            Image.new("RGB", (800, 600), "navy").save(img)
            check_dynamic_form(up["base_url"], img)
            db.x("""INSERT INTO photos(src_path, plate, plate_country, make, model, review, upload_status)
                    VALUES (?, 'AA123BB', 'SK', 'Škoda', 'Citigo', 'ok', 'queued')""", (str(img),))
            assert uploader.command("start")
            assert not uploader.command("start")
            assert not uploader.command("inspect")
            wait_state(uploader, "idle")
            assert len(RECEIVED) == 1 and RECEIVED[0]["file"]
            assert RECEIVED[0]["nomer"] == "AA123BB" and RECEIVED[0]["country"] == "sk"
            assert RECEIVED[0]["marka"] == "12" and RECEIVED[0]["model"] == "2"
            assert db.get(1)["upload_status"] == "done"
            assert uploader.status()["hour"] == 1

            # Neurčitý výsledok sa nesmie označiť ako úspech ani automaticky opakovať.
            srv.location = "/unknown"
            db.update(1, upload_status="queued")
            assert uploader.command("start")
            wait_state(uploader, "paused")
            assert db.get(1)["upload_status"] == "check"
            assert uploader.command("resume")
            wait_state(uploader, "idle")
            assert len(RECEIVED) == 2

            # Chyba v rovnakom dokumente (bez presmerovania).
            srv.form = FORM.replace('<form method="post"', """<div class="error" hidden>hidden</div>
                <div id="msg" class="error"></div>
                <form onsubmit="document.getElementById('msg').textContent='Bad photo';return false" method="post" """)
            db.update(1, upload_status="queued")
            assert uploader.command("start")
            wait_state(uploader, "paused")
            assert db.get(1)["upload_status"] == "failed"
            assert "Bad photo" in db.get(1)["upload_error"]

            # Pri manuálnom potvrdení má pauza vrátiť rozpracovanú fotku do fronty.
            srv.form = FORM
            up["auto_submit"] = False
            uploader._attention = lambda: uploader._page.evaluate("fetch('/lookup', {method:'POST', body:'lookup'})")
            db.update(1, upload_status="queued")
            assert uploader.command("start")
            wait_state(uploader, "waiting_user")
            assert uploader.command("pause")
            wait_state(uploader, "paused")
            assert db.get(1)["upload_status"] == "queued"
            assert uploader.command("resume")
            wait_state(uploader, "waiting_user")
            assert uploader.command("skip")
            wait_state(uploader, "idle")
            assert db.get(1)["upload_status"] == "skipped"
            assert len(RECEIVED) == 2
            uploader._attention = lambda: None

            # Neúplný formulár ostane na ručné dokončenie aj v automatickom režime.
            srv.form = FORM.replace("</form>", '<input name="mandatory" required></form>')
            up["auto_submit"] = True
            db.update(1, upload_status="queued")
            assert uploader.command("start")
            wait_state(uploader, "waiting_user")
            assert uploader.command("stop")
            wait_state(uploader, "idle")
            assert db.get(1)["upload_status"] == "queued" and len(RECEIVED) == 2

            up["max_per_hour"] = 1
            assert uploader.command("start")
            wait_state(uploader, "waiting_rate")
            assert uploader.command("stop")
            wait_state(uploader, "idle")
            assert len(RECEIVED) == 2

            # Overenie manuálneho odoslania na lokálnom formulári.
            up.update(max_per_hour=30, auto_submit=False, success_url_regex=r"/nomer\d+")
            srv.location = "/sk/nomer1002"
            srv.form = FORM
            uploader._attention = lambda: uploader._page.locator("button[type=submit]").click()
            assert uploader.command("start")
            wait_state(uploader, "idle")
            assert db.get(1)["upload_status"] == "done" and len(RECEIVED) == 3

            # Zmena schválenia alebo vznik duplicity po zaradení zastaví odoslanie.
            up["auto_submit"] = True
            for fields in ({"review": "pending"}, {"plate_country": ""}, {"dup_kind": "similar"}):
                updates = {"review": "ok", "plate_country": "SK", "upload_status": "queued"} | fields
                db.update(1, **updates)
                assert uploader.command("start")
                wait_state(uploader, "paused")
                assert db.get(1)["upload_status"] == "failed" and len(RECEIVED) == 3
            check_batch(uploader, db, up, srv, tmp)
            print("OK: lokálny formulár, dynamické polia, fronta, chyby, dávky, ručný režim aj limity.")
        finally:
            uploader.shutdown()
            db.conn().close()
            gc.collect()  # Uvoľní aj SQLite pripojenie ukončeného vlákna na Windows.
            srv.shutdown()


if __name__ == "__main__":
    main()
