"""Kontrola UI v samostatnej dočasnej databáze. Voliteľný argument je priečinok pre snímky."""
import json
import os
import socket
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from pathlib import Path
from unittest.mock import patch

import uvicorn
from PIL import Image
from playwright.sync_api import expect, sync_playwright

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))


def check_ui(url: str, out: Path | None, folder: Path) -> None:
    errors, writes = [], []
    with sync_playwright() as pw:
        browser = pw.chromium.launch()
        page = browser.new_page(viewport={"width": 1366, "height": 900})
        page.set_default_timeout(7000)
        page.on("pageerror", lambda exc: errors.append(str(exc)))
        page.on("console", lambda m: m.type == "error" and errors.append(m.text))
        page.on("request", lambda r: r.method == "PATCH" and writes.append(r.post_data_json))
        page.route("**/*", lambda route: route.continue_() if route.request.url.startswith(url) else route.abort())

        def screenshot(name):
            if out is not None:
                page.screenshot(path=out / f"ui_{name}.png", full_page=True)

        def photo(pid):
            return page.request.get(f"{url}api/photos/{pid}").json()

        page.goto(url)
        expect(page.locator("#w_plate")).to_have_value("BA121AB")
        expect(page.locator("#localMode")).to_have_attribute("aria-pressed", "true")
        screenshot("studio")
        page.click("#aiMode")
        expect(page.locator("#process")).to_have_text("Spracovať s AI")
        page.click("#nextPhoto")
        expect(page.locator("#position")).to_have_text("2 / 2")
        page.set_viewport_size({"width": 390, "height": 844})
        screenshot("phone")
        assert page.evaluate("document.documentElement.scrollWidth <= innerWidth")
        page.set_viewport_size({"width": 1366, "height": 900})
        page.click('[data-tab="import"]')
        expect(page.locator("#stats .stat").first).to_be_visible()
        screenshot("import")
        page.click('[data-tab="review"]')
        cards = page.locator("#grid .pc")
        expect(cards).to_have_count(2)
        expect(page.locator("#view")).to_have_value("all")
        expect(page.locator("#next")).to_be_disabled()
        first, second = cards.nth(0), cards.nth(1)
        first.locator(".imgwrap img").click()
        expect(page.locator("#modalInfo")).not_to_contain_text("GPS")
        page.keyboard.press("Escape")
        screenshot("review")

        # Pri skratke aj kliknutí sa musí vždy najprv dokončiť zápis upraveného poľa.
        plate = first.locator("input.plate")
        plate.fill("5au 5341")
        plate.press("Control+Enter")
        expect(second.locator("input.plate")).to_be_focused()
        expect(plate).to_have_value("5AU5341")
        assert writes == [{"plate": "5au 5341"}, {"review": "ok"}], writes
        assert photo(1)["review"] == "ok" and photo(1)["plate"] == "5AU5341"
        second.locator('[data-f="make"]').fill("Škoda")
        second.locator(".okb").click()
        expect(second.locator(".okb")).to_have_text("✓ Schválené")
        assert writes[-2:] == [{"make": "Škoda"}, {"review": "ok"}], writes
        second.locator(".okb").click()
        expect(second.locator(".okb")).to_have_text("✓ Schváliť")

        # Overenie výberu, kontroly súradníc a počtu fotiek po zmene filtra.
        first.locator(".selbox").check()
        page.click("#bulk summary")
        page.fill("#b_lat", "48.1")
        page.click("#bulkSave")
        expect(page.locator("#toast")).to_contain_text("obe súradnice")
        assert photo(1)["lat"] == 48.0
        page.fill("#b_lon", "17.1")
        with page.expect_response("**/api/photos/bulk"):
            page.click("#bulkSave")
        assert photo(1)["lat"] == 48.1 and photo(1)["lon"] == 17.1
        assert photo(2)["lat"] is None
        page.select_option("#view", "pending")
        expect(cards).to_have_count(1)
        expect(page.locator("#selcount")).to_have_text("0 vybraných")
        expect(cards.first).to_have_attribute("data-id", "2")
        cards.first.locator(".skipb").click()
        expect(cards).to_have_count(0)
        expect(page.locator("#count")).to_have_text("0 fotiek")
        page.click("#grid button")
        expect(cards).to_have_count(2)
        second.locator("input.plate").fill("")
        second.locator('[data-f="taken_at"]').fill("2026-03-16T10:00")
        page.click('[data-tab="export"]')
        expect(page.locator("#tab-export")).to_be_visible()
        row = photo(2)
        page.click('[data-tab="upload"]')
        page.click("#mapping summary")
        expect(page.locator("#mapTable tbody tr").first).to_be_visible()
        expect(page.locator("#upStart")).to_be_disabled()
        expect(page.locator("#qApproved")).to_be_enabled()
        page.click("#qApproved")
        expect(page.locator("#upStart")).to_be_enabled()
        assert photo(1)["upload_status"] == "queued" and photo(2)["upload_status"] == "none"
        assert page.request.get(url + "api/upload/sample").json()["id"] == 1
        def handle_prompt(dialog):
            if dialog.message.startswith("Vyprázdniť frontu"):
                dialog.accept()
            else:
                dialog.dismiss()

        page.on("dialog", handle_prompt)
        with page.expect_event("dialog") as prompt:
            page.click("#upTest")
        assert "Pripojiť fotku #1" in prompt.value.message
        assert not page.request.get(url + "api/status").json()["upload"]["browser_open"]
        page.click("#qClear")
        expect(page.locator("#upStart")).to_be_disabled()
        assert photo(1)["upload_status"] == "none"
        screenshot("upload")
        page.click('[data-tab="settings"]')
        expect(page.locator("#rawConfig")).not_to_have_value("")
        page.fill("#s_min_plate_conf", "0.85")
        with page.expect_response("**/api/config"):
            page.click("#saveSettings")
        assert page.request.get(url + "api/config").json()["recognition"]["min_plate_conf"] == 0.85
        page.click('[data-tab="review"]')
        cards.first.locator(".editPhoto").click()
        expect(page.locator("#w_plate")).to_have_value("5AU5341")
        page.click("#localMode")
        with page.expect_request("**/api/automation") as req:
            page.click("#process")
        assert req.value.post_data_json == {"ids": [1], "mode": "local"}
        expect(page.locator("#w_make")).to_have_value("Fiat")
        expect(page.locator("#w_model")).to_have_value("500")
        expect(page.locator("#overview")).to_contain_text("lokálne")
        page.fill("#w_model", "500e")
        page.click("#nextPhoto")
        expect(page.locator("#position")).to_have_text("2 / 2")
        assert photo(1)["model"] == "500e" and photo(1)["car_src"] == "manual"
        page.click("#previousPhoto")
        expect(page.locator("#w_plate")).to_have_value("5AU5341")
        page.click("#aiMode")
        with page.expect_request("**/api/automation") as req:
            page.click("#process")
        assert req.value.post_data_json == {"ids": [1], "mode": "ai"}
        expect(page.locator("#overview")).to_contain_text("s AI")
        expect(page.locator("#w_model")).to_have_value("500e")
        expect(page.locator("#suggestions")).to_contain_text("Fiat 500")
        page.click("#preparePhoto")
        expect(page.locator("#preparePhoto")).to_have_text("Vyplniť na PlatesMania")
        assert photo(1)["upload_status"] == "queued"
        with page.expect_event("dialog") as prompt:
            page.click("#preparePhoto")
        assert "Pripojiť fotku" in prompt.value.message
        assert not page.request.get(url + "api/status").json()["upload"]["browser_open"]
        # Výber priečinka je posledným krokom pred automatickým spustením.
        page.route("**/api/pick-folder", lambda route: route.fulfill(json={"folder": str(folder)}))
        page.uncheck("#publishRecursive")
        with page.expect_request("**/api/automation") as req:
            page.click("#addFolder")
        assert req.value.post_data_json == {"folder": str(folder), "mode":"ai", "publish": True, "recursive": False}
        expect(page.locator("#batchFigures")).to_contain_text("Na kontrolu 1")
        expect(page.locator("#holdReason")).to_be_visible()
        assert photo(1)["upload_status"] == "queued"
        assert photo(3)["review"] == "pending" and photo(3)["upload_status"] == "none"
        screenshot("batch")
        page.click("#batchReview")
        expect(page.locator("#view")).to_have_value("held")
        expect(cards).to_have_count(1)
        expect(cards.first.locator(".heldReason")).to_contain_text("ŠPZ")
        assert not page.request.get(url + "api/status").json()["upload"]["browser_open"]
        browser.close()
    assert not errors, errors
    assert not row["plate"] and row["date_src"] == "manual", (row["plate"], row["date_src"], writes)


def main():
    out = Path(sys.argv[1]) if len(sys.argv) > 1 else None
    with tempfile.TemporaryDirectory(prefix="plates-ui-") as tmp, socket.socket() as sock, ExitStack() as cleanup:
        root = Path(tmp)
        config = root / "config.json"
        config.write_text(json.dumps({"data_dir": str(root), "upload": {"base_url": "http://127.0.0.1"}}), encoding="utf-8")
        cleanup.enter_context(patch.dict(os.environ, PLATESMANIA_CONFIG=str(config)))
        from app.config import CONFIG_PATH, cfg
        if CONFIG_PATH != config or cfg.data["data_dir"] != str(root):
            raise RuntimeError("Nenačítala sa dočasná konfigurácia, test sa nespustí.")
        from app import db, lmstudio, recognize, vehicle
        from app.server import app
        prediction = {"make": "Fiat", "model": "500", "confidence": 0.98}
        cleanup.enter_context(patch.object(vehicle, "status", return_value={"ready": True, "model": "Test", "device": "CPU"}))
        cleanup.enter_context(patch.object(vehicle, "predict", return_value=prediction))
        cleanup.enter_context(patch.object(recognize, "get_alpr"))
        cleanup.enter_context(patch.object(recognize, "detect_plates", return_value=[]))
        cleanup.enter_context(patch.object(lmstudio, "setup", return_value={"ready": True, "model": "Test"}))
        cleanup.enter_context(patch.object(lmstudio, "analyze", return_value=prediction | {"plate": "5AU5341", "country": "SK"}))

        # Windows drží databázový súbor otvorený až do zatvorenia každého pripojenia.
        original_conn = db.conn
        connections = set()

        def tracked_conn():
            conn = original_conn()
            if conn not in connections:
                connections.add(conn)
                cleanup.callback(conn.close)
            return conn

        cleanup.enter_context(patch.object(db, "conn", tracked_conn))
        db.init()
        for pid in (1, 2):
            path = root / f"foto{pid}.jpg"
            Image.new("RGB", (800, 600), "#436B8C" if pid == 1 else "#755442").save(path)
            db.x("""INSERT INTO photos(src_path, width, height, stage, plate, plate_country,
                       plate_conf, country_conf, lat, taken_at, date_src)
                    VALUES (?,800,600,'analyzed',?,'SK',0.99,0.98,?,'2026-03-02T10:00:00','file')""",
                 (str(path), f"BA12{pid}AB", 48.0 if pid == 1 else None))
            db.update(pid, sha256=str(pid))
        sock.bind(("127.0.0.1", 0))
        port = sock.getsockname()[1]
        server = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="error"))
        thread = threading.Thread(target=server.run, kwargs={"sockets": [sock]}, daemon=True)
        thread.start()
        try:
            deadline = time.monotonic() + 10
            while not server.started:
                if not thread.is_alive() or time.monotonic() > deadline:
                    raise RuntimeError("Testovací server sa nespustil.")
                time.sleep(0.05)
            folder = root / "test folder"
            folder.mkdir()
            Image.new("RGB", (800, 600), "#436B8C").save(folder / "test.jpg")
            check_ui(f"http://127.0.0.1:{port}/", out, folder)
        finally:
            server.should_exit = True
            thread.join(timeout=10)
    print("OK - izolovaný test rozhrania")


if __name__ == "__main__":
    main()
