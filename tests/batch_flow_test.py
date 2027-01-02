"""CLI test celej dávky cez lokálne HTTP rozhranie a skutočný Chromium.

Spustenie: uv run python tests/batch_flow_test.py [--ai]
Všetky fotky sú syntetické. Obe služby používajú náhodný port na 127.0.0.1.
"""
import hashlib
import json
import os
import shutil
import socket
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from email import policy
from email.parser import BytesParser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest.mock import patch

import requests
import uvicorn

sys.path.insert(0, str(Path(__file__).resolve().parent))
# Cesta ku konfigurácii sa číta pri importe, skutočné nastavenia používateľa test nesmie ani otvoriť.
os.environ["PLATESMANIA_CONFIG"] = str(Path(tempfile.mkdtemp(prefix="plates-batch-")) / "config.json")
from helpers import picture

PICKER = """<select id="mySelect" name="country">
    <option value="si">Slovenia</option><option value="sk">Slovakia</option></select>
    <button id="checkbutton" type="button" onclick="location.href='/'+mySelect.value+'/add'">Next</button>"""
FORM = """<form method="post" action="/sk/add" enctype="multipart/form-data">
    <input type="file" id="filename" name="filename" required>
    <select id="ctype" name="ctype"><option value="1">Standard</option></select>
    <select id="region" name="region"><option value="">-</option><option>BA</option></select>
    <input id="digit" name="digit" required><input id="let2" name="let2" required>
    <input id="nomerpl" hidden>
    <select name="markaavto" required onchange="setTimeout(() => model.add(new Option('Fabia','22')),80)">
        <option value="">-</option><option value="11">Skoda</option></select>
    <select name="model" id="model" required><option value="">-</option></select>
    <input placeholder="Year"><input placeholder="Month"><input placeholder="Day">
    <button type="submit">Send</button></form>"""


class Gallery(BaseHTTPRequestHandler):
    def log_message(self, *args):
        pass

    def do_GET(self):
        html = {"/add": PICKER, "/sk/add": FORM}.get(self.path, "<p>OK</p>")
        self.send_response(200)
        self.send_header("Content-Type", "text/html; charset=utf-8")
        self.end_headers()
        self.wfile.write(html.encode())

    def do_POST(self):
        raw = self.rfile.read(int(self.headers["Content-Length"]))
        prefix = f"Content-Type: {self.headers['Content-Type']}\r\n\r\n".encode()
        message = BytesParser(policy=policy.default).parsebytes(prefix + raw)
        fields = {p.get_param("name", header="content-disposition"): p.get_payload(decode=True)
                  for p in message.iter_parts()}
        self.server.received.append((self.path, fields, self.server.config["upload"]["auto_submit"]))
        self.send_response(303)
        self.send_header("Location", f"/sk/nomer{1000 + len(self.server.received)}")
        self.end_headers()


def plate(pixels, **_):
    width = pixels.shape[1]
    return [{"text": f"BA{width}AB", "region": "Slovakia", "region_conf": .999,
             "conf": .45 if width == 808 else .999, "det_conf": .99, "area": 3000,
             "bbox": [.41, .61, .59, .66]}]


def car(image, *args, **kwargs):
    if image.width == 812:
        return {"make": "", "model": "", "confidence": 0.0, "alternatives": []}
    return {"make": "Škoda", "model": "Fabia", "confidence": .99, "source": "vehicle"}


def exercise(origin, gallery, folder, config, mode):
    payload = {"mode": mode, "folder": str(folder), "publish": True, "recursive": True}
    with requests.Session() as client:
        client.trust_env = False
        client.headers.update(Origin=origin)

        def get(path):
            result = client.get(origin + "/api/" + path, timeout=5, allow_redirects=False)
            result.raise_for_status()
            return result.json()

        api = origin + "/api/automation"
        for invalid in (None, f"http://127.0.0.1:{gallery.server_port}"):
            wrong = client.post(api, json=payload, headers={"Origin": invalid}, timeout=5, allow_redirects=False)
            assert wrong.status_code == 403 and not gallery.received
        assert get("config")["upload"]["auto_submit"] is False
        original = config.read_bytes()
        started = client.post(api, json=payload, timeout=5, allow_redirects=False)
        assert started.status_code == 200 and started.json()["ok"], started.text
        deadline = time.monotonic() + 35
        while True:
            status = get("status")
            job, upload = status["job"], status["upload"]
            assert job["state"] in ("running", "done"), job
            assert upload["state"] not in ("error", "waiting_user", "paused"), upload
            if job["state"] == "done" and upload["state"] == "idle":
                break
            if time.monotonic() > deadline:
                raise AssertionError(status)
            time.sleep(.10)
        assert job["result"]["processed"] == 4 and job["result"]["errors"] == 0, job
        assert job["result"]["approved"] == 2 and job["result"]["review"] == 2, job
        assert upload["batch"]["done"] == 2 and not upload["batch"]["active"], upload
        assert upload["auto_submit"] is False
        assert len(gallery.received) == 2
        assert get("config")["upload"]["auto_submit"] is False and original == config.read_bytes()
        rows = {r["plate"]: r for r in get("photos")["rows"]}
        assert set(rows) == {"BA800AB", "BA804AB", "BA808AB", "BA812AB", "BA816AB"}
        assert rows["BA800AB"]["upload_status"] == "queued"
        assert {r["plate"] for r in get("photos?view=held")["rows"]} == {"BA808AB", "BA812AB"}
        for key in ("BA808AB", "BA812AB"):
            assert rows[key]["review"] == "pending" and rows[key]["upload_status"] == "none", rows[key]
        sent = set()
        for path, fields, auto_submit in gallery.received:
            assert path == "/sk/add" and auto_submit is False
            key = (fields["region"] + fields["digit"] + fields["let2"]).decode()
            sent.add(key)
            assert fields["markaavto"] == b"11" and fields["model"] == b"22"
            assert fields["filename"] == Path(rows[key]["src_path"]).read_bytes()  # Vyhovujúca fotka sa nemení.
            assert rows[key]["review"] == "ok" and rows[key]["upload_status"] == "done"
        assert sent == {"BA804AB", "BA816AB"}, sent


def main():
    mode = "ai" if "--ai" in sys.argv else "local"
    config = Path(os.environ["PLATESMANIA_CONFIG"])
    root = config.parent
    with ExitStack() as cleanup:
        cleanup.callback(shutil.rmtree, root, ignore_errors=True)
        folder = root / "výber"
        (folder / "nested").mkdir(parents=True)
        for width in range(800, 820, 4):
            dest = root if width == 800 else folder / "nested" if width == 816 else folder
            picture(dest / f"{width}.jpg", (width, width * 3 // 4), width // 4, f"2026:03:08 10:00:{width - 800:02}", (48.377, 17.587))

        gallery = cleanup.enter_context(ThreadingHTTPServer(("127.0.0.1", 0), Gallery))
        target = f"http://127.0.0.1:{gallery.server_port}"
        config.write_text(json.dumps({"config_version": 2, "data_dir": str(root), "upload": {
            "base_url": target, "auto_submit": False, "auto_accepted": "2027-01-01", "min_interval_s": 0,
            "headless": True, "submit_timeout_s": 3}}), encoding="utf-8")
        from app.config import CONFIG_PATH, cfg
        cfg.load()
        if CONFIG_PATH != config or cfg.data_dir != root or cfg["upload"]["base_url"] != target:
            raise RuntimeError("Test vyžaduje samostatnú konfiguráciu a lokálnu galériu.")
        from app import db, recognize, vehicle, lmstudio
        from app.server import app, uploader

        gallery.received = []
        gallery.config = cfg
        threading.Thread(target=gallery.serve_forever, daemon=True).start()
        cleanup.callback(gallery.shutdown)
        connections = set()
        original_conn = db.conn

        def track():
            conn = original_conn()
            if conn not in connections:
                connections.add(conn)
                cleanup.callback(conn.close)
            return conn

        original_page = uploader._page_get
        pages = set()
        blocked = []

        def intercept(route):
            if route.request.url.startswith(target + "/"):
                route.continue_()
            else:
                blocked.append(route.request.url)
                route.abort()

        def local_page():
            page = original_page()
            if page not in pages:
                pages.add(page)
                page.route("**/*", intercept)
            return page

        cleanup.enter_context(patch.object(db, "conn", track))
        cleanup.enter_context(patch.object(uploader, "_attention"))
        cleanup.enter_context(patch.object(uploader, "_page_get", local_page))
        cleanup.enter_context(patch.object(recognize, "get_alpr"))
        cleanup.enter_context(patch.object(recognize, "device_info", return_value={"workers": 2}))
        cleanup.enter_context(patch.object(recognize, "detect_plates", plate))
        cleanup.enter_context(patch.object(vehicle, "status", return_value={"ready": True}))
        cleanup.enter_context(patch.object(vehicle, "predict", car))
        setup = cleanup.enter_context(patch.object(lmstudio, "setup", return_value={"ready": True, "model": "Test"}))

        def verify(image, plate_text, **kwargs):
            return {"make": "Škoda", "model": "Fabia", "plate": plate_text, "country": "SK", "confidence": .99}

        ai = cleanup.enter_context(patch.object(lmstudio, "analyze", side_effect=verify))
        db.init()
        old = root / "800.jpg"
        db.x("""INSERT INTO photos(src_path, sha256, plate, plate_country, make, model, stage, review, upload_status)
                VALUES (?, ?, 'BA800AB', 'SK', 'Škoda', 'Fabia', 'analyzed', 'ok', 'queued')""",
             (str(old), hashlib.sha256(old.read_bytes()).hexdigest()))
        sock = cleanup.enter_context(socket.socket())
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Lokálny server sa nespustil.")
                time.sleep(.05)
            exercise(f"http://127.0.0.1:{port}", gallery, folder, config, mode)
            assert not blocked
            assert (setup.call_count, ai.call_count) == ((1, 4) if mode == "ai" else (0, 0))
        finally:
            server.should_exit = True
            thread.join(timeout=12)
    print(f"OK ({mode}) – výber priečinka, schválenie, ručná kontrola a odoslanie iba do testovacej galérie.")


if __name__ == "__main__":
    main()
