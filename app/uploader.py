"""Automatické vypĺňanie a odosielanie formulára PlatesMania cez viditeľný prehliadač (Playwright).

Zásady:
* Používateľ sa prihlasuje sám v otvorenom okne prehliadača (relácia sa uloží do data/browser-profile).
* Ak sa objaví CAPTCHA / overenie „Just a moment“, nástroj sa POZASTAVÍ a čaká, kým ho používateľ
  vyrieši ručne. Nič sa neobchádza.
* Rýchlosť je obmedzená (min. interval, limit za hodinu a za deň). Dá sa pozastaviť a pokračovať;
  stav je v SQLite, takže po páde/vypnutí sa pokračuje tam, kde sa skončilo.
"""
from __future__ import annotations

import hashlib
import io
import json
import queue
import re
import threading
import time
import tempfile
import traceback
import unicodedata
from collections import deque
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from . import countries, db
from .config import DEFAULTS, cfg
from .exporter import needs_convert, save_jpeg
from .values import photo_values, render

CHALLENGE_SELECTORS = [
    "iframe[src*='challenges.cloudflare.com']", "iframe[src*='recaptcha']", "iframe[src*='hcaptcha']",
    ".g-recaptcha", ".h-captcha", ".cf-turnstile", "#challenge-form", "#cf-challenge-running",
]

FORM_DUMP_JS = r"""
() => {
  const out = [];
  const file = document.querySelector('input[type=file]');
  const root = file?.form || file?.closest('main, .container') || document.querySelector('main') || document;
  for (const el of root.querySelectorAll('input, select, textarea, button')) {
    if (['hidden', 'password', 'search'].includes(el.type) || el.closest('header, footer, nav')) continue;
    let label = '';
    if (el.id) { const l = document.querySelector(`label[for="${CSS.escape(el.id)}"]`); if (l) label = l.innerText.trim(); }
    if (!label && el.closest('label')) label = el.closest('label').innerText.trim();
    if (!label) { const p = el.closest('.form-group, .row, tr, li, div'); if (p) label = (p.innerText || '').trim(); }
    const tag = el.tagName.toLowerCase();
    let sel = el.id ? `#${CSS.escape(el.id)}` : (el.name ? `${tag}[name="${el.name}"]` : '');
    if (!sel && el.type === 'submit') sel = 'form:has(input[type=file]) ' + tag + '[type=submit]';
    const dataKey = el.getAttributeNames().find(k => /^data-[a-z-]+$/.test(k) && document.querySelectorAll('[' + k + ']').length === 1);
    if (!sel && dataKey) sel = '[' + dataKey + ']';
    if (!sel && el.placeholder) sel = tag + '[placeholder="' + CSS.escape(el.placeholder) + '"]';
    if (!sel) continue;
    const r = el.getBoundingClientRect();
    out.push({
      tag, type: el.type || '', name: el.name || '', id: el.id || '', placeholder: el.placeholder || '',
      required: el.required, maxLength: el.maxLength, disabled: el.disabled,
      classes: Array.from(el.classList).slice(0, 5),
      label: label.replace(/\s+/g, ' ').slice(0, 90), selector: sel, visible: r.width > 0 && r.height > 0,
      option_count: tag === 'select' ? el.options.length : 0,
      options: tag === 'select' ? Array.from(el.options).slice(0, 32).map(o => o.textContent.trim()) : [],
      option_values: tag === 'select' && ['ctype', 'region', 'fon'].includes(el.id)
        ? Array.from(el.options).slice(0, 32).map(o => o.value) : [],
      text: (tag === 'button' ? el.innerText : (el.type === 'submit' ? el.value : '') || '').trim().slice(0, 40),
    });
  }
  return {url: location.origin + location.pathname, title: document.title, forms: document.forms.length, fields: out};
}
"""


class Pause(Exception):
    pass


class Stop(Exception):
    pass


class Skip(Exception):
    pass


class FormError(Exception):
    pass


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


class Uploader:
    def __init__(self) -> None:
        self.state = "stopped"  # stopped|idle|running|paused|waiting_user|waiting_rate|error
        self.message = "Prehliadač nie je spustený."
        self.current_id: int | None = None
        self.next_at: float | None = None
        self.log: deque = deque(maxlen=400)
        self.form_dump: dict | None = None
        self._cmds: queue.Queue = queue.Queue()
        self._command_lock = threading.Lock()
        self._batch: dict | None = None
        self._batch_rows: deque[dict] = deque()
        self._batch_upload: dict | None = None
        self._thread: threading.Thread | None = None
        self._want: str | None = None
        self._skip = False
        self._pw = None
        self._ctx = None
        self._page = None
        p = cfg.data_dir / "form_dump.json"
        if p.exists():
            try:
                self.form_dump = json.loads(p.read_text(encoding="utf-8"))
            except Exception:  # noqa: BLE001
                pass

    # ---------------- verejné API (volané z webového servera) ----------------
    def batch_active(self) -> bool:
        return bool(self._batch and self._batch["active"])

    def command(self, cmd: str, **kw) -> bool:
        with self._command_lock:
            busy = self.state in ("running", "waiting_rate", "waiting_user")
            if cmd == "stop":
                if busy:
                    self._want = "stop"
                    self._log("Zastavujem…")
                elif self.state == "paused":
                    self._finish_batch(stopped=True)
                    self._set("idle", "Zastavené.")
                return True
            if cmd == "pause":
                if busy and self._want != "stop":
                    self._want = "pause"
                    self._log("Pozastavujem…")
                return True
            if cmd == "skip":
                if self.current_id is None:
                    return False
                self._skip = True
                return True
            if busy or (cmd == "resume" and self.state != "paused"):
                return False
            if self.batch_active():
                if cmd != "resume" or kw.get("manual_id") is not None:
                    return False
                cmd = "batch"  # pokračovanie nesmie siahnuť na bežnú frontu
            elif cmd == "batch":
                rows = kw.pop("batch_rows", None)
                if (not rows or self.state == "paused" or
                        any(not isinstance(r, dict) or type(r.get("id")) is not int or
                            r.get("review") != "ok" or r.get("upload_status") != "queued" for r in rows) or
                        len({r["id"] for r in rows}) != len(rows)):
                    return False
                self._batch_rows = deque(dict(r) for r in rows)
                self._batch_upload = deepcopy(cfg["upload"])
                self._batch = dict(total=len(rows), remaining=len(rows), done=0, review=0, check=0,
                                   active=True, stopped=False, review_ids=[], check_ids=[])
            self._want = None
            self._skip = False
            self._set("running", {"login": "Otváram prehliadač…", "inspect": "Otváram formulár…",
                                   "close": "Zatváram prehliadač…",
                                   "test_fill": "Pripravujem skúšobné vyplnenie…"}.get(cmd, "Spúšťam nahrávanie…"))
            self._ensure_thread()
            self._cmds.put((cmd, kw))
            return True

    def status(self) -> dict:
        hour, day = self._counts()
        cur = db.get(self.current_id) if self.current_id else None
        up = cfg["upload"]
        batch = self._batch
        if batch:
            batch = dict(batch, review_ids=batch["review_ids"][:], check_ids=batch["check_ids"][:],
                         paused=batch["active"] and self.state == "paused")
        return {
            "batch": batch,
            "state": self.state, "message": self.message, "current_id": self.current_id,
            "current_plate": cur.get("plate") if cur else None,
            "next_in": max(0, round(self.next_at - time.time())) if self.next_at and self.state == "waiting_rate" else None,
            "hour": hour, "day": day, "max_per_hour": up["max_per_hour"], "max_per_day": up["max_per_day"],
            "auto_submit": bool(batch and batch["active"]) or up["auto_submit"], "want": self._want,
            "log": list(self.log)[-80:],
            "browser_open": self._ctx is not None,
            "form_ts": (self.form_dump or {}).get("ts"),
        }

    def shutdown(self) -> None:
        self.command("stop")
        if self._thread and self._thread.is_alive():
            self._cmds.put(("shutdown", {}))
            self._thread.join(timeout=10)

    # ---------------- interné ----------------
    def _log(self, msg: str, pid: int | None = None) -> None:
        line = f"{datetime.now().strftime('%H:%M:%S')}  {msg}"
        self.log.append(line)

    def _set(self, state: str, msg: str | None = None) -> None:
        self.state = state
        if msg is not None:
            self.message = msg
            self._log(msg)

    def _ensure_thread(self) -> None:
        if self._thread is None or not self._thread.is_alive():
            self._thread = threading.Thread(target=self._loop, daemon=True, name="uploader")
            self._thread.start()

    def _loop(self) -> None:
        try:
            while True:
                try:
                    cmd, kw = self._cmds.get(timeout=0.5)
                except queue.Empty:
                    # Aj pri nečinnosti musí Playwright spracovať ručné zatvorenie okna.
                    if self._page is not None:
                        try:
                            self._page.wait_for_timeout(1)
                        except Exception:
                            self._page = None
                    continue
                try:
                    if cmd == "shutdown":
                        break
                    self._check_want()
                    if self._pw is None and cmd != "close":
                        from playwright.sync_api import sync_playwright

                        self._pw = sync_playwright().start()
                        self._check_want()
                    if cmd == "login":
                        self._do_login()
                    elif cmd == "inspect":
                        self._do_inspect(kw.get("country"))
                    elif cmd == "test_fill":
                        self._do_test_fill(kw.get("photo_id"))
                    elif cmd == "batch":
                        self._run_batch()
                    elif cmd in ("start", "resume"):
                        self._run_queue(kw.get("manual_id"))
                    elif cmd == "close":
                        self._close_browser()
                        self._set("stopped", "Prehliadač zatvorený.")
                except Stop:
                    self._finish_batch(stopped=True)
                    self._set("idle", "Zastavené.")
                except Pause as e:
                    with self._command_lock:
                        if cmd in ("start", "resume", "batch") and self._want != "stop":
                            self._set("paused", str(e) or "Pozastavené. Kliknite Pokračovať.")
                        else:
                            self._finish_batch(stopped=True)
                            self._set("idle", "Zastavené.")
                except Exception as e:  # noqa: BLE001
                    self._finish_batch(stopped=True)
                    self._set("error", f"Chyba: {e}")
                    self._log(traceback.format_exc().splitlines()[-1])
                    if "closed" in str(e).lower() or "Target" in str(e):
                        self._ctx = self._page = None
        finally:
            self._close_browser()
            try:
                if self._pw is not None:
                    self._pw.stop()
            except Exception:  # noqa: BLE001
                pass
            self._pw = None
            self.state = "stopped"

    # ---------- prehliadač ----------
    def _page_get(self):
        if self._ctx is not None:
            try:
                if self._page is None or self._page.is_closed():
                    pages = self._ctx.pages
                    self._page = pages[0] if pages else self._ctx.new_page()
                return self._page
            except Exception:  # noqa: BLE001
                self._ctx = self._page = None
        up = cfg["upload"]
        profile = cfg.data_dir / "browser-profile"
        profile.mkdir(parents=True, exist_ok=True)
        kw = dict(user_data_dir=str(profile), headless=bool(up.get("headless", False)), viewport=None, args=["--start-maximized"])
        if up.get("browser_channel"):
            kw["channel"] = up["browser_channel"]
        self._ctx = self._pw.chromium.launch_persistent_context(**kw)
        self._ctx.on("close", lambda *_: self._on_ctx_close())
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        return self._page

    def _on_ctx_close(self) -> None:
        self._ctx = self._page = None

    def _close_browser(self) -> None:
        try:
            if self._ctx is not None:
                self._ctx.close()
        except Exception:  # noqa: BLE001
            pass
        self._ctx = self._page = None

    def _url(self, path: str) -> str:
        return cfg["upload"]["base_url"].rstrip("/") + path

    # ---------- detekcia stavu stránky ----------
    def _has_challenge(self, page) -> bool:
        try:
            title = (page.title() or "").lower()
        except Exception:  # noqa: BLE001
            return False
        if "just a moment" in title or "attention required" in title or "chvíľku" in title:
            return True
        for s in CHALLENGE_SELECTORS:
            try:
                if page.locator(s).count() > 0:
                    return True
            except Exception:  # noqa: BLE001
                pass
        return False

    def _needs_login(self, page) -> bool:
        lp = cfg["upload"]["login_path"]
        try:
            if lp and lp in page.url:
                return True
            return page.locator("input[type=password]:visible").count() > 0
        except Exception:  # noqa: BLE001
            return False

    def _wait(self, page, ms: int = 500) -> None:
        try:
            page.wait_for_timeout(ms)
        except Exception:  # noqa: BLE001
            time.sleep(ms / 1000)

    def _check_want(self, allow_pause: bool = True) -> None:
        if self._want == "stop":
            raise Stop()
        if self._skip and self.current_id is not None:
            raise Skip()
        if allow_pause and self._want == "pause":
            raise Pause()

    def _attention(self) -> None:
        try:
            import winsound

            winsound.MessageBeep(winsound.MB_ICONEXCLAMATION)
        except Exception:  # noqa: BLE001
            pass
        try:
            self._page.bring_to_front()
        except Exception:  # noqa: BLE001
            pass

    def _wait_user(self, page, msg: str, still_blocked, timeout_s: float | None = None) -> None:
        prev = self.state
        self._set("waiting_user", msg)
        self._attention()
        t0 = time.time()
        while still_blocked():
            self._wait(page, 1000)
            self._check_want()
            if page.is_closed():
                raise FormError("Okno prehliadača bolo zatvorené.")
            if timeout_s and time.time() - t0 > timeout_s:
                raise FormError("Vypršal čas čakania na používateľa.")
        self._check_want()
        self._set(prev if prev != "waiting_user" else "running", "Pokračujem.")

    def _check_origin(self, page) -> None:
        target = urlsplit(cfg["upload"]["base_url"])
        current = urlsplit(page.url)
        if (target.scheme, target.netloc.lower()) != (current.scheme, current.netloc.lower()):
            raise FormError("Otvorila sa iná stránka. Skontrolujte adresu a prihlásenie.")

    def _goto_add(self, page) -> None:
        add = self._url(cfg["upload"]["add_path"])
        page.goto(add, wait_until="domcontentloaded", timeout=60000)
        for _ in range(10):
            if self._has_challenge(page) and not page.locator("input[type=file]").count():
                self._wait_user(page, "Prehliadač zobrazil overenie (CAPTCHA/„Just a moment“). Dokončite ho ručne v okne prehliadača.",
                                lambda: self._has_challenge(page))
                continue
            if self._needs_login(page):
                self._wait_user(page, "Nie ste prihlásený. Prihláste sa v okne prehliadača – potom sa pokračuje automaticky.",
                                lambda: self._needs_login(page))
                page.goto(add, wait_until="domcontentloaded", timeout=60000)
                continue
            self._check_origin(page)
            return
        raise FormError("Nepodarilo sa otvoriť stránku pridania fotky.")

    def _country_step(self, page, code: str) -> bool:
        """Na /add sa najprv vyberá galéria. Jednostránkové formuláre ostávajú bez zmeny."""
        self._check_origin(page)
        country = page.locator("select#mySelect[name=country]")
        file = page.locator("input[type=file]")
        if file.count() or not country.count():
            return False
        code = (code or "").strip().upper()
        if not code:
            raise FormError("Chýba krajina ŠPZ. Doplňte ju v Pracovni.")
        names = [countries.pm_code(code), code, countries.name_en(code), countries.name_sk(code)]
        if code == "CZ":
            names.append("Czechia")
        self._set("running", f"Vyberám galériu {code}…")
        if not self._select(country, names, {"wait_options_ms": 2000}):
            raise FormError(f"Krajina {code} nie je v ponuke PlatesMania. Skontrolujte krajinu ŠPZ.")
        self._wait(page, 350)
        self._check_want()
        self._check_origin(page)
        button = page.locator("#checkbutton")
        if not file.count() and country.count() and button.is_visible():
            button.click(timeout=5000)
        for _ in range(40):
            self._check_want()
            self._check_origin(page)
            if file.count():
                return True
            if self._has_challenge(page):
                self._wait_user(page, "Dokončite overenie v prehliadači.",
                                lambda: self._has_challenge(page) and not file.count())
            if self._needs_login(page):
                raise FormError("Prihlásenie vypršalo. Prihláste sa v prehliadači a skúste znova.")
            self._wait(page, 250)
        raise FormError(f"Po výbere {code} sa neotvoril formulár s fotkou. Skontrolujte ďalší krok v prehliadači.")

    # ---------- vypĺňanie ----------
    def _select(self, loc, candidates: list[str], spec: dict) -> bool:
        cands = [c.strip() for c in candidates if c and c.strip()]
        if not cands:
            return True
        vehicle = spec.get("key") in ("make", "model")
        deadline = time.monotonic() + int(spec.get("wait_options_ms", 3000)) / 1000
        while True:
            opts = loc.evaluate("""el => el.disabled ? [] : Array.from(el.options || [])
                .filter(o => !o.matches(':disabled') && !o.hidden && o.value)
                .map(o => [o.value, o.label.trim()])""") if not vehicle or loc.is_visible() else []
            for c in cands:
                nc = _norm(c)
                if vehicle:
                    # „500“ je názov modelu. Rovnako očíslovaný interný záznam môže byť iné auto.
                    matches = [v for v, label in opts if label.casefold() == c.casefold()]
                    if not matches and nc:
                        matches = [v for v, label in opts if _norm(label) == nc]
                    if len(matches) > 1:
                        return False
                    match = matches[0] if matches else None
                else:
                    match = next((v for v, label in opts if v == c or nc and nc in (_norm(v), _norm(label))), None)
                if match is not None:
                    self._check_want()
                    loc.select_option(value=match, force=not vehicle, timeout=5000)
                    return not vehicle or loc.input_value() == match
            if time.monotonic() >= deadline:
                return False
            self._check_want()
            time.sleep(0.2)

    def _submit_button(self, page):
        self._check_origin(page)
        selector = cfg["upload"]["submit_selector"]
        if selector == DEFAULTS["upload"]["submit_selector"]:
            return page.locator("form:has(input[type=file])").locator("button[type=submit], input[type=submit]")
        return page.locator(selector)

    def _split_plate(self, page, code: str, plate: str) -> list[str]:
        """Vyplň len známe viditeľné časti. Neznámy formát potrebuje ručnú kontrolu."""
        def part(selector: str, text: str) -> bool:
            self._check_want()
            field = page.locator(selector)
            if not field.is_visible():
                return False
            if field.evaluate("el => el.tagName") == "SELECT":
                return self._select(field, [text], {"wait_options_ms": 1200})
            field.fill(text, timeout=3000)
            field.blur()
            return field.input_value().upper() == text

        manual = [f"zadajte ŠPZ {plate} ({code}) ručne a skontrolujte typ tabuľky"]
        if code == "SK" and re.fullmatch(r"[A-Z]{2}[A-Z0-9]{5}", plate) and page.locator("#nomerpl").count():
            if self._sk_type(page, plate):
                # Pri voľbe Vanity Plates sa #let2 presunie pred päťznakové #nomerpl.
                if part("#let2", plate[:2]) and part("#nomerpl", plate[2:]):
                    return ["overte typ a vzhľad personalizovanej ŠPZ"]
            elif part("#region", plate[:2]) and part("#digit", plate[2:5]) and part("#let2", plate[5:]):
                return []
        if code == "CZ" and re.fullmatch(r"\d[A-Z][A-Z0-9]\d{4}", plate) and page.locator("#b1").count():
            if (part("#b1", plate[0]) and part("#region", plate[1]) and part("#b2", plate[2])
                    and part("#digit1", plate[3:])):
                return []
        return manual

    def _photo_date(self, page, form, values: dict, label: str) -> list[str]:
        source = values.get("date_src")
        if source not in ("manual", "exif"):
            return []  # Čas zmeny súboru neudáva deň fotenia.
        warning = [f"skontrolujte dátum fotenia ({label})"]
        try:
            parts = datetime.strptime(values["date"], "%Y-%m-%d").strftime("%Y-%m-%d").split("-")
        except (KeyError, TypeError, ValueError):
            return warning
        inputs = [form.locator(f'input[placeholder="{name}" i]:visible') for name in ("Year", "Month", "Day")]
        for _ in range(5):
            if all(field.count() == 1 and field.is_editable() for field in inputs):
                break
            self._check_want()
            self._wait(page, 150)
        else:
            # Pri automatickom načítaní z EXIF môžu zostať všetky tri polia skryté.
            return [] if source == "exif" and not any(field.count() for field in inputs) else warning
        for field, part in zip(inputs, parts):
            current = field.input_value().strip()
            if current and current not in (part, str(int(part))):
                return warning
        for field, part in zip(inputs, parts):
            self._check_origin(page)
            if not field.input_value().strip():
                field.fill(part, timeout=2000)
                field.blur()
        if any(field.input_value().strip() not in (part, str(int(part))) for field, part in zip(inputs, parts)):
            return warning
        return []

    def _fill(self, page, values: dict, *, trial: bool = False, batch_file=None, remember=None) -> list[str]:
        warnings = []
        code = values.get("country", "")
        selected = self._country_step(page, code)
        form = page.locator("form:has(input#filename[type=file])")
        pm = form.count() == 1 and form.locator("select#ctype").count() == 1
        make_selected = False
        if pm:
            path = urlsplit(page.url).path.strip("/").split("/")
            if len(path) == 2 and path[1] == "add" and path[0] not in {code.lower(), countries.pm_code(code)}:
                raise FormError("Otvorená galéria nezodpovedá krajine ŠPZ.")
            if batch_file and not selected and not (len(path) == 2 and path[1] == "add"):
                raise FormError("Pred odoslaním overte galériu pre krajinu ŠPZ.")
            if not values.get("make"):
                warnings.append("doplňte výrobcu a model vozidla")
            elif not values.get("model"):
                warnings.append("doplňte model vozidla")
        defaults = {f["key"]: f for f in DEFAULTS["upload"]["fields"]}
        if batch_file:
            active = [f for f in cfg["upload"]["fields"] if f.get("enabled", True)]
            for key in ("plate", "file", "make", "model", "country"):
                if key == "country" and (selected or pm):
                    continue
                mapped = [f for f in active if f.get("key") == key]
                if len(mapped) != 1 or mapped[0].get("type") != defaults[key]["type"] or (
                        key != "file" and mapped[0].get("value") != defaults[key]["value"]):
                    raise FormError(f"Skontrolujte mapovanie poľa „{key}“ pred odoslaním.")
            if sum(f.get("type") == "file" for f in active) != 1:
                raise FormError("Skontrolujte mapovanie poľa na fotku.")
        attached = False
        for spec in cfg["upload"]["fields"]:
            if not spec.get("enabled", True):
                continue
            self._check_want()
            self._check_origin(page)
            t = spec.get("type", "text")
            sel = spec.get("selector", "")
            key = spec.get("key", sel)
            original = defaults.get(key, {})
            builtin = sel == original.get("selector") and t == original.get("type")
            if key == "country" and (selected or (pm and builtin)):
                continue
            if t == "wait":
                self._wait(page, int(spec.get("ms", 1000)))
                continue
            if t == "wait_for":
                page.wait_for_selector(sel, timeout=int(spec.get("timeout_ms", 15000)))
                continue
            if t == "file":
                val = values.get("file")
            else:
                val = render(spec.get("value", ""), values) if t != "click" else "x"
            if not val or (t == "select" and not val.strip(" |")):
                if spec.get("required"):
                    raise FormError(f"Chýba hodnota pre povinné pole „{key}“. Doplňte ju v Pracovni.")
                continue
            if pm and builtin and key == "plate":
                warnings.extend(self._split_plate(page, code, val))
                if remember and not warnings:
                    parts = ("digit", "let2") if code == "SK" else ("b1", "b2", "digit1")
                    for part in ("ctype", "region", *parts):
                        remember(key, form.locator("#" + part))
                continue
            if pm and builtin and key == "date":
                warnings.extend(self._photo_date(page, form, values, val))
                continue
            if pm and builtin and key == "place":
                place = form.locator('input[placeholder="Photo location" i]:visible')
                if batch_file and values.get("lat") and values.get("lon") and not spec.get("required"):
                    # Miesto odvodené z GPS nenahrádza automatickú polohu zo súboru.
                    continue
                if place.count() == 1 and place.is_editable() and not place.input_value().strip():
                    if not values.get("lat") and not values.get("lon"):
                        place.fill(val, timeout=2500)
                        place.blur()
                if (place.count() == 1 and place.input_value().strip() == val and place.get_attribute("name")
                        and not place.evaluate("el => el.matches('.ui-autocomplete-input,[role=combobox],[list]')")):
                    continue
                # Pri našepkávaní nestačí viditeľný text, výber miesta overí používateľ.
                warnings.append(f"skontrolujte miesto fotenia ({val})")
                continue
            if pm and builtin and key == "comment":
                sel = 'textarea[name="dop"]'
            if pm and builtin and key in ("make", "model"):
                if key == "model" and not make_selected:
                    warnings.append(f"skontrolujte model vozidla ({val}) po výbere výrobcu")
                    continue
                matches = form.locator(sel)
            else:
                matches = page.locator(sel)
            loc = matches.first
            try:
                loc.wait_for(state="attached", timeout=int(spec.get("timeout_ms", 5000)))
            except Exception:  # noqa: BLE001
                if spec.get("required"):
                    raise FormError(f"Pole „{key}“ sa vo formulári nenašlo (selektor: {sel}). Upravte mapovanie polí.")
                warnings.append(f"pole {key} nenájdené")
                continue
            self._check_origin(page)
            if batch_file and matches.count() != 1:
                raise FormError(f"Pole „{key}“ nie je vo formulári jednoznačné.")
            if t == "file":
                if not loc.evaluate("el => el.type === 'file' && (!el.form || new URL(el.form.action).origin === location.origin)"):
                    raise FormError("Skontrolujte pole na fotku a cieľ formulára.")
                if batch_file:
                    if page.locator("input[type=file]").count() != 1:
                        raise FormError("Formulár neobsahuje jednoznačné pole na fotku.")
                    val = batch_file()
                loc.set_input_files(val, timeout=10000)
                attached = True
            elif t == "text":
                if not loc.is_visible() or not loc.is_editable():
                    warnings.append(f"skontrolujte pole {key} ({val})")
                    continue
                if key == "date" and loc.get_attribute("type") == "date" and values.get("date"):
                    val = values["date"]
                loc.fill(val, timeout=4000)
                if loc.input_value() != val:
                    warnings.append(f"skontrolujte pole {key} ({val})")
            elif t == "type":
                loc.fill("")
                loc.press_sequentially(val, delay=50)
                if trial and (spec.get("suggest_selector") or spec.get("press")):
                    warnings.append(f"potvrďte návrh pre {key} ručne")
                elif spec.get("suggest_selector"):
                    try:
                        page.locator(spec["suggest_selector"]).first.click(timeout=4000)
                    except Exception:  # noqa: BLE001
                        warnings.append(f"návrh pre {key} sa nezobrazil")
                elif spec.get("press"):
                    loc.press(spec["press"])
            elif t == "select":
                selected_option = self._select(loc, val.split("|"), spec)
                if key == "make":
                    make_selected = selected_option
                if not selected_option:
                    if spec.get("required"):
                        raise FormError(f"V zozname „{key}“ chýba hodnota „{val}“.")
                    warnings.append(f"{key}: hodnota „{val.split('|')[0]}“ nie je v zozname")
            elif t == "checkbox":
                if val.lower() in ("1", "true", "yes", "ano", "áno"):
                    loc.check(force=True)
                else:
                    loc.uncheck(force=True)
            elif t == "click":
                if trial or loc.evaluate("el => !!el.closest('button[type=submit],input[type=submit],button:not([type])')"):
                    warnings.append(f"kliknutie „{key}“ ponechané na ručné potvrdenie")
                    continue
                loc.click(timeout=4000)
            if remember and not warnings and key in ("plate", "file", "make", "model", "country"):
                remember(key, loc)
            self._wait(page, int(spec.get("wait_after_ms", 300)))
        if not attached:
            raise FormError("Chýba aktívne mapovanie poľa na fotku.")
        return warnings

    def _success(self, page) -> bool:
        up = cfg["upload"]
        url = page.url.split("#")[0]
        succ_sel = up.get("success_selector") or ""
        succ_re = up.get("success_url_regex") or ""
        if succ_sel or succ_re:
            return bool((succ_re and re.search(succ_re, url)) or
                        (succ_sel and page.locator(succ_sel).filter(visible=True).count()))
        return bool(re.fullmatch(r"/[a-z]{2}/nomer\d+/?", urlsplit(url).path, re.I))

    def _await_result(self, page, start_url: str, manual: bool, posted) -> str:
        up = cfg["upload"]
        err_sel = up.get("error_selector")
        timeout = float(up.get("submit_timeout_s", 120))
        started = None if manual else time.monotonic()
        origin = urlsplit(start_url)[:2]
        while True:
            self._wait(page, 350)
            self._check_want()
            if page.is_closed():
                raise RuntimeError("Okno prehliadača bolo zatvorené.")
            if self._has_challenge(page):
                if self.state != "waiting_user":
                    self._set("waiting_user", "Objavilo sa overenie – dokončite ho ručne v prehliadači.")
                    self._attention()
                started = None
                continue
            url = page.url.split("#")[0]
            if urlsplit(url)[:2] != origin or self._needs_login(page):
                raise RuntimeError("Prehliadač opustil formulár alebo vyžaduje prihlásenie.")
            if err_sel:
                errors = page.locator(err_sel).filter(visible=True).all_inner_texts()
                error = next((msg.strip() for msg in errors if msg.strip()), "")
                if error and (not manual or posted()):
                    raise FormError("Stránka hlási chybu: " + error[:300])
            if posted() and self._success(page):
                return url.split("?")[0]
            if url != start_url.split("#")[0] and not (up.get("success_selector") or up.get("success_url_regex")):
                raise RuntimeError("Stránka sa zmenila, ale nahratie sa nepotvrdilo.")
            if started is None and (not manual or posted() or url != start_url.split("#")[0]):
                started = time.monotonic()
            if started is not None and time.monotonic() - started > timeout:
                raise TimeoutError("Po odoslaní sa nepotvrdil úspech (časový limit).")

    # ---------- rýchlosť ----------
    def _counts(self) -> tuple[int, int]:
        h = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
        d = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
        r = db.q1("SELECT SUM(ts>=?) h, SUM(ts>=?) d FROM upload_log WHERE status IN ('done','check')", (h, d)) or {}
        return int(r.get("h") or 0), int(r.get("d") or 0)

    def _rate_wait(self) -> tuple[float, str]:
        up = cfg["upload"]
        now = datetime.now()
        last = db.q1("SELECT MAX(ts) t FROM upload_log WHERE status IN ('done','check')")
        wait, why = 0.0, ""
        if last and last.get("t"):
            el = (now - datetime.fromisoformat(last["t"])).total_seconds()
            if el < float(up["min_interval_s"]):
                wait, why = float(up["min_interval_s"]) - el, "minimálny interval"
        for hours, limit, label in ((1, int(up["max_per_hour"]), "hodinový limit"), (24, int(up["max_per_day"]), "denný limit")):
            if limit <= 0:
                continue
            since = (now - timedelta(hours=hours)).isoformat(timespec="seconds")
            rows = db.q("SELECT ts FROM upload_log WHERE status IN ('done','check') AND ts>=? ORDER BY ts", (since,))
            if len(rows) >= limit:
                oldest = datetime.fromisoformat(rows[len(rows) - limit]["ts"])
                w = (oldest + timedelta(hours=hours) - now).total_seconds() + 5
                if w > wait:
                    wait, why = w, label
        return wait, why

    def _sleep(self, page, seconds: float) -> None:
        end = time.time() + seconds
        self.next_at = end
        while time.time() < end:
            self._check_want()
            if page is not None:
                self._wait(page, 500)
            else:
                time.sleep(0.5)
        self.next_at = None

    # ---------- príprava súboru ----------
    def _batch_payload(self, row: dict) -> dict:
        """Do prehliadača odovzdaj overené bajty, nikdy cestu k staršiemu exportu."""
        src = Path(row["src_path"])
        data = src.read_bytes()
        if not row.get("sha256") or hashlib.sha256(data).hexdigest() != row["sha256"]:
            raise FormError("Obsah fotky sa zmenil. Znova ju načítajte a skontrolujte.")
        if needs_convert(str(src)):
            with tempfile.TemporaryDirectory() as folder:
                dst = Path(folder) / "photo.jpg"
                save_jpeg(io.BytesIO(data), str(dst), int(float(cfg["max_upload_mb"]) * 1024 * 1024),
                          int(cfg["jpeg_quality"]), int(cfg.get("max_side_px") or 0))
                data = dst.read_bytes()
        self._check_want()
        if db.get(row["id"]) != row or self._batch_upload != cfg["upload"]:
            raise FormError("Od schválenia sa zmenili údaje fotky alebo nastavenia nahrávania.")
        return {"name": f"foto-{row['id']}.jpg", "mimeType": "image/jpeg", "buffer": data}

    def _prepare_file(self, row: dict) -> str:
        src = row["src_path"]
        if not Path(src).is_file():
            raise FormError(f"Súbor neexistuje: {src}")
        if row.get("out_path"):
            out = Path(row["out_path"])
            if out.is_file() and out.stat().st_mtime >= Path(src).stat().st_mtime and not needs_convert(str(out)):
                return str(out)
        if not needs_convert(src):
            return src
        tmp = cfg.data_dir / "upload_tmp"
        tmp.mkdir(exist_ok=True)
        dst = tmp / f"{row['id']}.jpg"
        save_jpeg(src, str(dst), int(float(cfg["max_upload_mb"]) * 1024 * 1024), int(cfg["jpeg_quality"]),
                  int(cfg.get("max_side_px") or 0))
        return str(dst)

    # ---------- príkazy ----------
    def _do_login(self) -> None:
        page = self._page_get()
        page.goto(self._url(cfg["upload"]["login_path"]), wait_until="domcontentloaded", timeout=60000)
        self._wait_user(page, "Prihláste sa na PlatesMania v otvorenom okne prehliadača (relácia sa zapamätá).",
                        lambda: self._has_challenge(page) or self._needs_login(page), timeout_s=900)
        self._set("idle", "Prihlásenie zistené. Môžete spustiť nahrávanie.")

    def _sk_type(self, page, plate: str) -> bool:
        """Vyberie typ aj pri otvorení formulára so zapamätanými voľbami."""
        vanity = not re.fullmatch(r"[A-Z]{2}\d{3}[A-Z]{2}", plate)
        kind = "9" if vanity else "1"
        if not self._select(page.locator("select#ctype"), [kind], {"wait_options_ms": 1000}):
            raise FormError("Chýba typ slovenskej ŠPZ. Skontrolujte formulár.")
        page.locator("#nomerpl" if vanity else "#digit").wait_for(state="visible", timeout=4000)
        return vanity

    def _inspect_form(self, country: str | None = None) -> dict:
        page = self._page_get()
        self._set("running", "Otváram formulár na preskúmanie…")
        self._goto_add(page)
        sample = {} if country else self._pick_row(None) or {}
        country = country or sample.get("plate_country") or "SK"
        selected = self._country_step(page, country)
        if country == "SK" and sample.get("plate") and page.locator("#ctype").count() and page.locator("#nomerpl").count():
            self._sk_type(page, sample["plate"])
        self._wait(page, 900)
        self._check_origin(page)
        dump = page.evaluate(FORM_DUMP_JS)
        dump["country"] = country if selected else ""
        dump["ts"] = db.now()
        return dump

    def _do_inspect(self, country: str | None = None) -> None:
        dump = self._inspect_form(country)
        self.form_dump = dump
        (cfg.data_dir / "form_dump.json").write_text(json.dumps(dump, ensure_ascii=False, indent=2), encoding="utf-8")
        if not any(f["type"] == "file" for f in dump["fields"]):
            raise FormError("Na stránke chýba pole na fotku. Skontrolujte prihlásenie a zvolenú krajinu.")
        self._set("idle", f"Formulár {dump['country']} je otvorený. Našlo sa {len(dump['fields'])} prvkov.")

    def _pick_row(self, photo_id: int | None) -> dict | None:
        if photo_id:
            return db.get(int(photo_id))
        return (db.q1("SELECT * FROM photos WHERE upload_status='queued' ORDER BY taken_at, id LIMIT 1")
                or db.q1("SELECT * FROM photos WHERE review<>'skip' AND plate<>'' AND plate_country<>'' "
                         "AND upload_status NOT IN ('done','check','uploading') AND stage IN ('scanned','analyzed') "
                         "ORDER BY review='ok' DESC, id LIMIT 1"))

    def _do_test_fill(self, photo_id: int | None) -> None:
        row = self._pick_row(photo_id)
        if not row:
            raise FormError("Nie je žiadna fotka na skúšku.")
        page = self._page_get()
        self._set("running", f"Skúšobné vyplnenie (fotka #{row['id']}, {row.get('plate')})…")
        self._goto_add(page)
        values = photo_values(row)
        values["file"] = self._prepare_file(row)
        warns = self._fill(page, values, trial=True)
        self._set("idle", "Formulár je pripravený na kontrolu. Aplikácia neklikla na Odoslať." +
                  (f" Upozornenia: {'; '.join(warns)}" if warns else ""))

    def _next_row(self) -> dict | None:
        return db.q1("""SELECT * FROM photos WHERE upload_status='queued' AND upload_error IS NOT ?
                        ORDER BY taken_at, id LIMIT 1""", (db.BATCH_MARKER,))

    def _finish_batch(self, stopped: bool = False) -> None:
        batch = self._batch
        if not batch or not batch["active"]:
            return
        if stopped and self._batch_rows:
            # Ani pri novom štarte bežnej fronty sa zvyšok dávky nesmie odoslať.
            ids = [row["id"] for row in self._batch_rows]
            with db.conn() as conn:
                for pos in range(0, len(ids), 500):
                    part = ids[pos:pos + 500]
                    rows = conn.execute(f"""UPDATE photos SET upload_status='none', review='pending',
                        upload_error='Dávka bola zastavená pred odoslaním.', updated_at=?
                        WHERE id IN ({','.join('?' * len(part))}) AND upload_status='queued'
                        AND review='ok' RETURNING id""", [db.now(), *part])
                    batch["review_ids"].extend(r["id"] for r in rows)
            batch["review"] = len(batch["review_ids"])
            self._batch_rows.clear()
        self._batch_upload = None
        self.next_at = None
        batch.update(active=False, stopped=stopped, remaining=0)

    def _run_batch(self) -> None:
        """Jednorazové odosielanie je viazané na pôvodný výber aj po pauze."""
        batch = self._batch
        while self._batch_rows:
            self._check_want()
            if self._batch_upload != cfg["upload"]:
                raise FormError("Nastavenia nahrávania sa zmenili. Dávka bola zastavená.")
            wait, why = self._rate_wait()
            if wait > 0:
                self._set("waiting_rate", f"Čakám {int(wait)} s ({why})…")
                self._sleep(self._page, wait)
                continue
            row = self._batch_rows[0]
            pid = row["id"]
            self._set("running", f"Pripravujem fotku #{pid} na odoslanie…")
            try:
                self._upload_one(self._page_get(), row, batch=True)
            finally:
                # Pri prerušení po pokuse o odoslanie je stav „check“. Túto položku neopakuj.
                state = (db.get(pid) or {}).get("upload_status")
                if state != "queued":
                    self._batch_rows.popleft()
                    batch["remaining"] = len(self._batch_rows)
                    result = state if state in ("done", "check") else "review"
                    batch[result] += 1
                    if result != "done":
                        batch[result + "_ids"].append(pid)
        self._finish_batch()
        self._set("idle", f"Dávka dokončená. Nahrané {batch['done']}, na kontrolu {batch['review']}, "
                          f"na overenie {batch['check']}.")

    def _batch_review(self, pid: int, reason: str) -> None:
        if db.x("""UPDATE photos SET review='pending', upload_status='none', upload_error=?, updated_at=?
                   WHERE id=? AND upload_status='uploading'""", (reason, db.now(), pid)):
            db.log_upload(pid, "review", reason)
            self._set("running", f"#{pid} na kontrolu. {reason}")

    def _run_queue(self, manual_id=None) -> None:
        processed = False
        self._set("running", "Nahrávanie spustené.")
        while True:
            self._check_want()
            row = self._next_row()
            if manual_id is not None:
                if processed:
                    self._set("idle", "Spracovanie vybranej fotky sa skončilo.")
                    return
                if not row or row["id"] != manual_id or cfg["upload"]["auto_submit"]:
                    raise FormError("Poradie alebo režim sa zmenili. Skontrolujte Nahrávanie.")
            if not row:
                self._set("idle", "Vo fronte už nie sú ďalšie fotky." if processed else
                          "Zatiaľ nič nečaká. V Pracovni schváľte fotku a zaraďte ju na nahrávanie.")
                return
            wait, why = self._rate_wait()
            if wait > 0:
                self._set("waiting_rate", f"Čakám {int(wait)} s ({why})…")
                self._sleep(self._page, wait)
                self._set("running", "Pokračujem v nahrávaní.")
                continue
            self._upload_one(self._page_get(), row)
            processed = True

    def _upload_one(self, page, row: dict, *, batch: bool = False) -> None:
        pid = row["id"]
        snapshot = row
        if not db.x("UPDATE photos SET upload_status='uploading', upload_error=CASE WHEN ? THEN upload_error END "
                    "WHERE id=? AND upload_status='queued'", (batch, pid)):
            return  # Medzitým bola fotka odobratá z fronty.
        self._skip = False
        self.current_id = pid
        up = self._batch_upload if batch else cfg["upload"]
        auto = batch or up["auto_submit"]
        posted = False
        attempted = False
        waiting = False
        watching = False
        start_url = ""

        def watch_request(request):
            nonlocal posted
            if request.method != "POST" or urlsplit(request.url)[:2] != urlsplit(start_url)[:2]:
                return
            # Našepkávanie a pomocné požiadavky stránky nie sú odoslaním fotky.
            if request.resource_type == "document" and request.frame == page.main_frame:
                posted = True
            elif (request.resource_type in ("xhr", "fetch") and
                  request.headers.get("content-type", "").lower().startswith("multipart/form-data")):
                posted = True

        def batch_file():
            nonlocal start_url, watching
            data = self._batch_payload(row)
            self._check_origin(page)
            start_url = page.url
            page.on("request", watch_request)
            watching = True
            return data

        # Závislé polia sa môžu po výbere modelu alebo po ručnom overení znova zmeniť.
        fields = []
        read_field = """el => !el.disabled && el.form?.querySelector('input[type=file]') &&
            el.value ? [el.value, el.selectedOptions?.[0]?.label, el.files?.[0]?.size] : null"""

        def remember(key, loc):
            value = loc.evaluate(read_field, timeout=1500)
            if not value:
                raise FormError(f"Skontrolujte pole „{key}“ vo formulári na fotku.")
            fields.append((key, loc, value))

        try:
            self._check_want()
            row = db.get(pid)
            if batch:
                if row != (snapshot | {"upload_status": "uploading"}):
                    raise FormError("Údaje fotky sa od schválenia zmenili.")
                if not row.get("make") or not row.get("model") or row.get("plate_alt"):
                    raise FormError("Skontrolujte vozidlo a alternatívne čítanie ŠPZ.")
                if db.q1("""SELECT id FROM photos WHERE id<>? AND sha256=?
                            AND upload_status IN ('done','check','uploading') LIMIT 1""", (pid, row["sha256"])):
                    raise FormError("Rovnaká fotka už bola odoslaná alebo čaká na overenie.")
            if not row.get("plate") or not row.get("plate_country") or row["review"] != "ok":
                raise FormError("Skontrolujte ŠPZ, krajinu a stav schválenia fotky.")
            if (batch or up["skip_duplicates"]) and row["dup_kind"] in ("exact", "similar"):
                raise FormError("Fotka je označená ako duplicita. Skontrolujte ju pred nahrávaním.")
            file = row["src_path"] if batch else self._prepare_file(row)
            self._check_want()
            self._goto_add(page)
            self._check_want()
            values = photo_values(row)
            values["file"] = file
            warns = self._fill(page, values, trial=batch, batch_file=batch_file if batch else None,
                               remember=remember if batch else None)
            self._check_want()
            self._check_origin(page)
            if batch and not warns and self._has_challenge(page):
                self._wait_user(page, "Dokončite overenie v prehliadači.",
                                lambda: self._has_challenge(page) and not posted)
                self._check_origin(page)
            if row != db.get(pid) or up != cfg["upload"]:
                raise FormError("Počas vypĺňania sa zmenili údaje alebo nastavenia. Skontrolujte ich a skúste znova.")
            if batch and (page.url != start_url or posted):
                raise FormError("Stránka sa zmenila alebo odoslanie začalo počas vypĺňania.")
            start_url = page.url
            if self._success(page):
                raise FormError("Podmienka úspechu je splnená už pred odoslaním. Skontrolujte nastavenia.")
            if self._has_challenge(page):
                warns.append("vyriešte CAPTCHA")
            if auto and not warns:
                btn = self._submit_button(page).filter(visible=True)
                if btn.count() != 1:
                    warns.append("skontrolujte tlačidlo odoslania")
                elif not btn.evaluate("""el => {
                    if (!el.form || el.disabled || el.form.querySelector(':invalid')) return false;
                    const target = new URL(el.hasAttribute('formaction') ? el.formAction : el.form.action, document.baseURI);
                    return target.origin === location.origin && (el.formMethod || el.form.method) === 'post' &&
                        Array.from(el.form.elements).some(e => e.type === 'file' && e.files.length);
                }"""):
                    warns.append("skontrolujte povinné polia a cieľ formulára")
            if batch and warns:
                raise FormError("; ".join(warns))
            for key, loc, value in fields:
                if loc.evaluate(read_field, timeout=1500) != value:
                    raise FormError(f"Pole „{key}“ sa počas vypĺňania zmenilo.")
            manual = not auto or bool(warns)
            if not watching:
                page.on("request", watch_request)
                watching = True
            self._check_want()
            if manual:
                waiting = True
                note = "; ".join(warns) + ". " if warns else ""
                self._set("waiting_user", f"#{pid} {row['plate']}: {note}Skontrolujte formulár a kliknite Odoslať (alebo Preskočiť).")
                self._attention()
            else:
                if posted:
                    raise FormError("Odoslanie už začalo počas vypĺňania.")
                attempted = True
                btn.click(timeout=5000)
            url = self._await_result(page, start_url, manual, lambda: posted)
            db.update(pid, upload_status="done", uploaded_at=db.now(), upload_url=url, upload_error=None)
            db.log_upload(pid, "done", url)
            self._set("running", f"✔ #{pid} {row.get('plate')} nahrané.")
        except (Stop, Pause, Skip) as e:
            if attempted or posted:
                self._mark_uncertain(pid, "Nahrávanie bolo prerušené.", pause=not batch)
                if isinstance(e, Skip):
                    return
                raise
            if batch:
                if isinstance(e, Skip):
                    self._batch_review(pid, "Preskočené používateľom.")
                    return
                db.x("UPDATE photos SET upload_status='queued' WHERE id=? AND upload_status='uploading'", (pid,))
                raise
            if isinstance(e, Skip):
                db.update(pid, upload_status="skipped", upload_error="Preskočené používateľom")
                db.log_upload(pid, "skipped")
                self._set("running", f"⏭ #{pid} preskočené.")
            else:
                db.update(pid, upload_status="queued")
                raise
        except Exception as e:  # noqa: BLE001
            msg = str(e)[:500]
            if batch:
                if attempted or posted:
                    self._mark_uncertain(pid, msg, pause=False)
                else:
                    self._batch_review(pid, msg)
                return
            if not isinstance(e, FormError) and (attempted or waiting):
                self._mark_uncertain(pid, msg)
            db.update(pid, upload_status="failed", upload_error=msg)
            db.log_upload(pid, "failed", msg)
            raise Pause(f"Pozastavené. Fotka #{pid}: {msg}") from e
        finally:
            self.current_id = None
            if watching:
                page.remove_listener("request", watch_request)

    def _mark_uncertain(self, pid: int, reason: str, *, pause: bool = True) -> None:
        msg = f"{reason} Overte na PlatesMania, či sa fotka nahrala."
        if db.x("UPDATE photos SET upload_status='check', upload_error=?, updated_at=? "
                "WHERE id=? AND upload_status='uploading'", (msg, db.now(), pid)):
            db.log_upload(pid, "check", msg)
        if pause:
            raise Pause(f"Pozastavené. Fotka #{pid}: {msg}")
        self._set("running", f"#{pid} na overenie. {msg}")


uploader = Uploader()
