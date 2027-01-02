"""Vypĺňanie a odosielanie formulára PlatesMania cez viditeľný prehliadač (Playwright).

Zásady:
* Používateľ sa prihlasuje sám v otvorenom okne prehliadača (relácia sa uloží do data/browser-profile).
* Ak sa objaví CAPTCHA alebo overenie „Just a moment“, nástroj sa POZASTAVÍ a čaká, kým ho používateľ
  vyrieši ručne. Nič sa neobchádza.
* Predvolene nástroj formulár iba pripraví a odosiela používateľ. Automatické odosielanie treba výslovne
  zapnúť, lebo podmienky webu (bod 11a) automatizovaný prístup bez súhlasu zakazujú. Má odstup aj limity.
* Stav je v SQLite, takže po páde alebo vypnutí sa pokračuje tam, kde sa skončilo. Neistý pokus sa neopakuje.
"""
from __future__ import annotations

import hashlib
import json
import queue
import re
import threading
import time
import traceback
import unicodedata
from collections import deque
from copy import deepcopy
from datetime import datetime, timedelta
from pathlib import Path
from urllib.parse import urlsplit

from . import countries, db, learning, photo, plates, pmform, rules
from .config import DEFAULTS, cfg
from .exporter import ascii_fold
from .jobs import jobs
from .values import photo_values, render, site_text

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

LANDING_JS = r"""() => {
  const seen = el => { const r = el.getBoundingClientRect(); return r.width > 0 && r.height > 0; };
  const text = el => (el.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 200);
  const list = (sel, n) => Array.from(document.querySelectorAll(sel)).filter(el => !el.closest('header, footer, nav') && seen(el))
    .map(text).filter(Boolean).slice(0, n);
  const links = {};
  for (const a of document.querySelectorAll('a[href*="/nomer"]')) {
    const m = new URL(a.href, location.href).pathname.match(/^\/[a-z]{2}\/nomer(\d+)/i);
    if (m && !links[m[0]]) links[m[0]] = text(a.closest('li, tr, article, .panel, .row') || a) || text(a);
  }
  return {url: location.href, title: document.title, links: Object.entries(links).slice(0, 60),
    alerts: list('[role=alert], [class*=alert], [class*=success], [class*=notice], [class*=message]', 4), heads: list('h1, h2', 2)};
}"""

# Malý pomocník priamo v okne webu. Nezasahuje do formulára ani neodosiela.
PANEL_JS = r"""data => {
  document.getElementById('plates-tool-panel')?.remove();
  document.querySelectorAll('[data-plates-todo]').forEach(el => { el.style.outline = ''; delete el.dataset.platesTodo; });
  if (!data) return;
  const host = document.createElement('div');
  host.id = 'plates-tool-panel';
  const root = host.attachShadow({mode: 'open'});
  const css = new CSSStyleSheet();
  css.replaceSync(`:host{all:initial;position:fixed;left:18px;bottom:18px;z-index:2147483000}
    .box{font:14px/1.45 "Segoe UI",system-ui,sans-serif;width:318px;background:#fff;color:#192338;border:1px solid #cfd9ea;
      border-radius:14px;box-shadow:0 10px 34px #14284a3d;padding:14px 16px}
    .top{display:flex;justify-content:space-between;color:#596880;font-size:12px}
    .plate{font:700 20px/1.3 Consolas,monospace;letter-spacing:1px;margin:5px 0 7px}
    ul{margin:6px 0 0;padding-left:18px} li{margin:3px 0} .ok{color:#087455}
    .row{display:flex;gap:8px;margin-top:12px}
    button{font:600 13px "Segoe UI",system-ui,sans-serif;border:1px solid #cfd9ea;background:#fff;color:#192338;border-radius:8px;
      padding:8px 12px;cursor:pointer} button.main{background:#205be7;border-color:#205be7;color:#fff}`);
  root.adoptedStyleSheets = [css];
  const add = (parent, tag, text, cls) => { const el = document.createElement(tag); if (text) el.textContent = text;
    if (cls) el.className = cls; parent.appendChild(el); return el; };
  const box = add(root, 'div', '', 'box'), top = add(box, 'div', '', 'top');
  add(top, 'span', 'PlatesMania Tool'); add(top, 'span', data.position || '');
  if (data.plate) add(box, 'div', data.plate, 'plate');
  add(box, 'div', data.title, data.todo?.length ? '' : 'ok');
  if (data.todo?.length) { const ul = add(box, 'ul'); data.todo.forEach(t => add(ul, 'li', t.text)); }
  const row = add(box, 'div', '', 'row');
  data.buttons.forEach(([label, action, main]) => { const b = add(row, 'button', label, main ? 'main' : '');
    b.type = 'button'; b.onclick = () => { b.disabled = true; window.platesTool?.(action); }; });
  document.documentElement.appendChild(host);
  let first = true;
  for (const t of data.todo || []) {
    let el = null;
    try { el = t.selector && document.querySelector('form:has(input[type=file]) ' + t.selector); } catch {}
    if (!el) continue;
    el.dataset.platesTodo = '1';
    el.style.outline = '3px solid #e59b12';
    if (first) { el.scrollIntoView({block: 'center'}); first = false; }
  }
}"""


class Pause(Exception):
    pass


class Stop(Exception):
    pass


class Skip(Exception):
    pass


class FormError(Exception):
    pass


class NotSent(Exception):
    """Formulár sa zavrel alebo opustil skôr, než sa niečo odoslalo."""


# Označenia, ktoré môže počas vypĺňania zmeniť iná úloha. Formulára ani odosielanej kópie sa netýkajú.
_ASIDE = {"updated_at", "dup_of", "dup_kind", "out_path", "error"}


TEMPO = {"min_interval_s", "max_per_hour", "max_per_day"}


def _rules(upload: dict) -> dict:
    """Nastavenia, ktoré sa počas odosielania nesmú zmeniť. Tempo medzi ne nepatrí."""
    return {k: v for k, v in upload.items() if k not in TEMPO}


def _edited(row: dict, now: dict | None) -> bool:
    return now is None or any(now[k] != v for k, v in row.items() if k not in _ASIDE)


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKD", str(s or "")).encode("ascii", "ignore").decode().lower()
    return re.sub(r"[^a-z0-9]", "", s)


class _Watch:
    """Sleduje, či okno naozaj odoslalo fotku."""

    def __init__(self, page) -> None:
        self.page, self.origin = page, urlsplit(page.url)[:2]
        self.sent = False       # odoslanie formulára
        self.transfer = False   # prenos súboru na pozadí, napr. editor fotky
        self.links: dict[str, str] = {}
        self._replies: list = []
        page.context.on("request", self._request)
        page.context.on("response", self._response)

    def _request(self, request) -> None:
        if request.method != "POST" or urlsplit(request.url)[:2] != self.origin:
            return
        multipart = request.headers.get("content-type", "").lower().startswith("multipart/form-data")
        if request.resource_type == "document":
            # Vyhľadávanie ani našepkávanie nie sú odoslaním fotky.
            if multipart or request.is_navigation_request():
                self.sent = True
        elif request.resource_type in ("xhr", "fetch") and multipart:
            self.transfer = True

    def _response(self, response) -> None:
        request = response.request
        if request.method == "POST" and request.resource_type in ("xhr", "fetch") and urlsplit(response.url)[:2] == self.origin:
            self._replies.append(response)

    def read_replies(self) -> None:
        """Odpoveď na prenos môže obsahovať adresu novej fotky."""
        while self._replies:
            try:
                text = self._replies.pop(0).text()[:20000].replace("\\/", "/")
            except Exception:  # noqa: BLE001 - telo už nemusí byť dostupné
                continue
            for path in re.findall(r"/[a-z]{2}/nomer\d+", text, re.I):
                self.links.setdefault(path, "")

    @property
    def any(self) -> bool:
        return self.sent or self.transfer

    def close(self) -> None:
        for event, handler in (("request", self._request), ("response", self._response)):
            try:
                self.page.context.remove_listener(event, handler)
            except Exception:  # noqa: BLE001 - okno už môže byť zatvorené
                pass


class Uploader:
    def __init__(self) -> None:
        self.state = "stopped"  # stopped|idle|running|paused|waiting_user|waiting_rate|error
        self.message = "Prehliadač nie je spustený."
        self.current_id: int | None = None
        self.next_at: float | None = None
        self.todo: list[dict] = []
        self.question: dict | None = None
        self.log: deque = deque(maxlen=400)
        self.form_dump: dict | None = None
        self._cmds: queue.Queue = queue.Queue()
        self._command_lock = threading.Lock()
        self._batch: dict | None = None
        self._batch_rows: deque[dict] = deque()
        self._batch_upload: dict | None = None
        self._run: dict | None = None  # priebeh ručného nahrávania: {"done": n, "total": n}
        self._thread: threading.Thread | None = None
        self._want: str | None = None
        self._skip = False
        self._answer: bool | None = None
        self._manual = False  # dialógy webu patria používateľovi
        self._dialog = None
        self._notices: list[str] = []
        self._form: dict | None = None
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

    def busy(self) -> bool:
        return self.state in ("running", "waiting_rate", "waiting_user")

    def command(self, cmd: str, **kw) -> bool:
        with self._command_lock:
            busy = self.busy()
            if cmd == "stop":
                if busy:
                    self._want = "stop"
                    self._log("Zastavujem…")
                elif self.state == "paused":
                    self._finish_batch(stopped=True)
                    self._run = None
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
            if cmd == "answer":
                if not self.question or type(kw.get("done")) is not bool:
                    return False
                self._answer = kw["done"]
                return True
            if busy or (cmd == "resume" and self.state != "paused"):
                return False
            if self.batch_active():
                if cmd != "resume" or kw.get("only"):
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
            "batch": batch, "run": dict(self._run) if self._run else None,
            "state": self.state, "message": self.message, "current_id": self.current_id,
            "current_plate": plates.pretty(cur["plate_country"], cur["plate"]) if cur else None,
            "todo": [t["text"] for t in self.todo], "question": self.question, "dialog": bool(self._dialog),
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
    def _log(self, msg: str) -> None:
        self.log.append(f"{datetime.now().strftime('%H:%M:%S')}  {msg}")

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
                        self._run_queue(kw.get("only"), resume=cmd == "resume")
                    elif cmd == "close":
                        self._close_browser()
                        self._set("stopped", "Prehliadač zatvorený.")
                except Stop:
                    self._finish_batch(stopped=True)
                    self._run = None
                    self._set("idle", "Zastavené.")
                except Pause as e:
                    with self._command_lock:
                        if cmd in ("start", "resume", "batch") and self._want != "stop":
                            self._set("paused", str(e) or "Pozastavené. Kliknite na Pokračovať.")
                        else:
                            self._finish_batch(stopped=True)
                            self._run = None
                            self._set("idle", "Zastavené.")
                except Exception as e:  # noqa: BLE001
                    self._finish_batch(stopped=True)
                    self._run = None
                    self._set("error", _explain(e))
                    self._log(traceback.format_exc().splitlines()[-1])
                    if "closed" in str(e).lower() or "Target" in str(e):
                        self._ctx = self._page = None
                finally:
                    self.todo, self.question = [], None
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
                    self._attach(self._page)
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
        self._ctx.expose_binding("platesTool", lambda source, action: self._trusted(source) and self._panel_action(action))
        self._ctx.expose_binding("platesForm", lambda source, form: self._trusted(source) and self._submitted(form))
        self._page = self._ctx.pages[0] if self._ctx.pages else self._ctx.new_page()
        self._attach(self._page)
        return self._page

    def _attach(self, page) -> None:
        """Bez vlastnej obsluhy by Playwright každý alert aj confirm webu okamžite zrušil a používateľ by ho nevidel."""
        page.on("dialog", self._on_dialog)
        try:
            session = page.context.new_cdp_session(page)
            session.send("Page.enable")
            session.on("Page.javascriptDialogClosed", lambda _event: setattr(self, "_dialog", None))
        except Exception:  # noqa: BLE001 - bez udalosti sa stav dialógu overí pri ďalšom kroku
            pass

    def _on_dialog(self, dialog) -> None:
        text = re.sub(r"\s+", " ", dialog.message or "").strip()[:300]
        if text:
            self._log(f"Web hlási: {text}")
        if self._manual and dialog.type != "beforeunload":
            self._dialog = dialog  # Odpovie používateľ priamo v okne.
            return
        if text:
            self._notices.append(text)
        try:
            dialog.accept() if dialog.type in ("alert", "beforeunload") else dialog.dismiss()
        except Exception:  # noqa: BLE001
            pass

    def _trusted(self, source) -> bool:
        """Väzby smie použiť iba hlavná stránka webu, nie reklama v rámci ani iný web."""
        page, frame = source.get("page"), source.get("frame")
        return page is not None and page == self._page and frame == page.main_frame \
            and urlsplit(frame.url)[:2] == urlsplit(cfg["upload"]["base_url"])[:2]

    def _submitted(self, form) -> None:
        if isinstance(form, dict):
            self._form = form

    def _panel_action(self, action) -> None:
        if action == "skip":
            self._skip = True
        elif action == "pause" and self._want != "stop":
            self._want = "pause"
        elif action in ("yes", "no") and self.question:
            self._answer = action == "yes"

    def _panel(self, page, data: dict | None) -> None:
        try:
            page.evaluate(PANEL_JS, data)
        except Exception:  # noqa: BLE001 - pomocník je doplnok, formulár funguje aj bez neho
            pass

    def _on_ctx_close(self) -> None:
        self._ctx = self._page = self._dialog = None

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

    def _asks_login(self, page) -> bool:
        """Odhlásenému používateľovi web namiesto formulára ukáže iba odkaz na prihlásenie."""
        lp = cfg["upload"]["login_path"]
        return bool(lp and not page.locator("input[type=file], select#mySelect").count()
                    and page.locator(f'a[href$="{lp}"]:visible').count())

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

    def _goto_add(self, page, path: str = "") -> None:
        add = self._url(path or cfg["upload"]["add_path"])
        page.goto(add, wait_until="domcontentloaded", timeout=60000)
        for _ in range(10):
            if self._has_challenge(page) and not page.locator("input[type=file]").count():
                self._wait_user(page, "Prehliadač zobrazil overenie (CAPTCHA alebo „Just a moment“). Dokončite ho v okne prehliadača.",
                                lambda: self._has_challenge(page))
                continue
            if self._asks_login(page):
                page.goto(self._url(cfg["upload"]["login_path"]), wait_until="domcontentloaded", timeout=60000)
            if self._needs_login(page):
                self._wait_user(page, "Prihláste sa na PlatesMania v okne prehliadača. Potom sa pokračuje samo.",
                                lambda: self._needs_login(page))
                page.goto(add, wait_until="domcontentloaded", timeout=60000)
                continue
            self._check_origin(page)
            return
        raise FormError("Nepodarilo sa otvoriť stránku pridania fotky.")

    def _open_form(self, page, code: str) -> str:
        """Otvorí formulár galérie. Známu adresu použije priamo, inak prejde cez výber krajiny."""
        key = f"{cfg['upload']['base_url'].rstrip('/')}|{(code or '').upper()}"
        known = learning.best("gallery", key)
        if known:
            self._goto_add(page, known)
            if page.locator(pmform.FORM).count() == 1 and urlsplit(page.url).path.rstrip("/") == known:
                return known
            learning.forget("gallery", key)
        self._goto_add(page)
        if self._country_step(page, code):
            path = urlsplit(page.url).path.rstrip("/")
            if re.fullmatch(r"/[a-z]{2}/add", path, re.I):
                learning.remember("gallery", key, path)
                return path
        return ""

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
        self._set("running", f"Vyberám galériu {code}…")
        value = countries.find_option(code, country.evaluate(pmform.OPTIONS_JS))
        if not value:
            raise FormError(f"PlatesMania nemá galériu pre krajinu {countries.name_sk(code) or code}. Skontrolujte krajinu ŠPZ.")
        self._check_want()
        country.select_option(value=value, force=True, timeout=5000)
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
                path = urlsplit(page.url).path.strip("/").split("/")
                if len(path) == 2 and path[1] == "add" and path[0].lower() != value.lower():
                    raise FormError("Otvorená galéria nezodpovedá krajine ŠPZ.")
                return True
            if self._has_challenge(page):
                self._wait_user(page, "Dokončite overenie v prehliadači.",
                                lambda: self._has_challenge(page) and not file.count())
            if self._needs_login(page) or self._asks_login(page):
                raise FormError("Prihlásenie vypršalo. Prihláste sa v prehliadači a skúste znova.")
            self._wait(page, 250)
        raise FormError(f"Po výbere {code} sa neotvoril formulár s fotkou. Skontrolujte ďalší krok v prehliadači.")

    # ---------- vypĺňanie ----------
    def _fill(self, page, row: dict, file, *, trial: bool = False, batch: bool = False, alone: bool = False,
              remember=None) -> list[dict]:
        """Vyplní formulár a vráti, čo treba overiť. file je obsah fotky alebo funkcia, ktorá ho dodá."""
        values = photo_values(row)
        remember = remember or (lambda key, loc: None)
        if page.locator(pmform.FORM).count() == 1 and page.locator(pmform.FORM).locator("select#ctype").count() == 1:
            return self._fill_gallery(page, row, values, file, trial=trial, alone=alone or batch, remember=remember)
        return self._fill_mapped(page, row, values, file, trial=trial, batch=batch, remember=remember)

    def _attach_file(self, page, loc, file, remember) -> None:
        self._check_origin(page)
        if not loc.evaluate("el => el.type === 'file' && (!el.form || new URL(el.form.action).origin === location.origin)"):
            raise FormError("Skontrolujte pole na fotku a cieľ formulára.")
        loc.set_input_files(file() if callable(file) else file, timeout=15000)
        remember("file", loc)

    def _fill_gallery(self, page, row, values, file, *, trial, alone, remember) -> list[dict]:
        if page.locator("input[type=file]").count() != 1:
            raise FormError("Formulár neobsahuje jednoznačné pole na fotku.")
        self._attach_file(page, page.locator(pmform.FORM).locator("input#filename"), file, remember)
        self._wait(page, 250)
        filler = pmform.Filler(page, row, wait=self._wait, check=self._check_want, remember=remember, alone=alone,
                               suggest=None if alone else lambda options: self._suggest_generation(row, options))
        try:
            todo = filler.run(site_text(row))
        except pmform.Mismatch as exc:
            raise FormError(str(exc)) from exc
        # Vlastné polia z pokročilého mapovania doplnia iba to, čo vstavané vypĺňanie nepozná.
        builtin = {f["key"] for f in DEFAULTS["upload"]["fields"]}
        for spec in cfg["upload"]["fields"]:
            if spec.get("enabled", True) and spec.get("key") not in builtin:
                todo += self._fill_field(page, spec, values, trial=trial)
        return todo

    def _suggest_generation(self, row, options: list[str]) -> str:
        if not cfg["lmstudio"]["enabled"]:
            return ""
        from . import lmstudio, recognize
        try:
            _, small = recognize.load_image(row["src_path"], need_pixels=False)
            return lmstudio.choose_generation(small, f"{row.get('make')} {row.get('model')}", options)
        except Exception as exc:  # noqa: BLE001 - návrh je voliteľný
            self._log(f"Návrh generácie sa nepodaril. {exc}")
            return ""

    def _fill_mapped(self, page, row, values, file, *, trial, batch, remember) -> list[dict]:
        """Všeobecný formulár podľa pokročilého mapovania."""
        todo = []
        active = [f for f in cfg["upload"]["fields"] if f.get("enabled", True)]
        defaults = {f["key"]: f for f in DEFAULTS["upload"]["fields"]}
        if batch:
            for key in ("plate", "file", "make", "model", "country"):
                mapped = [f for f in active if f.get("key") == key]
                if len(mapped) != 1 or mapped[0].get("type") != defaults[key]["type"] or (
                        key != "file" and mapped[0].get("value") != defaults[key]["value"]):
                    raise FormError(f"Skontrolujte mapovanie poľa „{key}“ pred odoslaním.")
        if sum(f.get("type") == "file" for f in active) != 1:
            raise FormError("Chýba jednoznačné mapovanie poľa na fotku.")
        for key, text in (("make", "doplňte výrobcu a model vozidla"), ("model", "doplňte model vozidla")):
            if not values.get(key):
                todo.append({"text": text, "selector": ""})
                break
        for spec in active:
            self._check_want()
            if spec.get("type") == "file":
                loc = self._find(page, spec, batch)
                if page.locator("input[type=file]").count() != 1:
                    raise FormError("Formulár neobsahuje jednoznačné pole na fotku.")
                self._attach_file(page, loc, file, remember)
            else:
                todo += self._fill_field(page, spec, values, trial=trial, strict=batch,
                                         remember=remember if not todo else None)
            self._wait(page, int(spec.get("wait_after_ms", 300)))
        return todo

    def _find(self, page, spec, strict: bool = False):
        sel, key = spec.get("selector", ""), spec.get("key") or spec.get("selector", "")
        matches = page.locator(sel)
        try:
            matches.first.wait_for(state="attached", timeout=int(spec.get("timeout_ms", 5000)))
        except Exception:  # noqa: BLE001
            if spec.get("required"):
                raise FormError(f"Pole „{key}“ sa vo formulári nenašlo (selektor: {sel}). Upravte mapovanie polí.")
            return None
        self._check_origin(page)
        if strict and matches.count() != 1:
            raise FormError(f"Pole „{key}“ nie je vo formulári jednoznačné.")
        return matches.first

    def _fill_field(self, page, spec, values, *, trial=False, strict=False, remember=None) -> list[dict]:
        t, sel, key = spec.get("type", "text"), spec.get("selector", ""), spec.get("key") or spec.get("selector", "")
        todo: list[dict] = []

        def note(text):
            todo.append({"text": text, "selector": sel if re.fullmatch(r"[#\w\[\]=\"'-]+", sel) else ""})

        self._check_origin(page)
        if t == "wait":
            self._wait(page, int(spec.get("ms", 1000)))
            return todo
        if t == "wait_for":
            page.wait_for_selector(sel, timeout=int(spec.get("timeout_ms", 15000)))
            return todo
        val = render(spec.get("value", ""), values) if t != "click" else "x"
        if not val or (t == "select" and not val.strip(" |")):
            if spec.get("required"):
                raise FormError(f"Chýba hodnota pre povinné pole „{key}“. Doplňte ju v Pracovni.")
            return todo
        loc = self._find(page, spec, strict)
        if loc is None:
            note(f"pole {key} nenájdené")
            return todo
        if t == "text":
            if not loc.is_visible() or not loc.is_editable():
                note(f"skontrolujte pole {key} ({val})")
                return todo
            if key == "date" and loc.get_attribute("type") == "date" and values.get("date"):
                val = values["date"]
            loc.fill(val, timeout=4000)
            if loc.input_value() != val:
                note(f"skontrolujte pole {key} ({val})")
        elif t == "type":
            loc.fill("")
            loc.press_sequentially(val, delay=50)
            if trial and (spec.get("suggest_selector") or spec.get("press")):
                note(f"potvrďte návrh pre {key} ručne")
            elif spec.get("suggest_selector"):
                try:
                    page.locator(spec["suggest_selector"]).first.click(timeout=4000)
                except Exception:  # noqa: BLE001
                    note(f"návrh pre {key} sa nezobrazil")
            elif spec.get("press"):
                loc.press(spec["press"])
        elif t == "select":
            if not self._select(loc, val.split("|"), spec):
                if spec.get("required"):
                    raise FormError(f"V zozname „{key}“ chýba hodnota „{val}“.")
                note(f"{key}: hodnota „{val.split('|')[0]}“ nie je v zozname")
        elif t == "checkbox":
            loc.check(force=True) if val.lower() in ("1", "true", "yes", "ano", "áno") else loc.uncheck(force=True)
        elif t == "click":
            if trial or loc.evaluate("el => !!el.closest('button[type=submit],input[type=submit],button:not([type])')"):
                note(f"kliknutie „{key}“ ponechané na ručné potvrdenie")
                return todo
            loc.click(timeout=4000)
        if remember and not todo and key in ("plate", "make", "model", "country"):
            remember(key, loc)
        return todo

    def _select(self, loc, candidates: list[str], spec: dict) -> bool:
        cands = [c.strip() for c in candidates if c and c.strip()]
        if not cands:
            return True
        vehicle = spec.get("key") in ("make", "model")
        deadline = time.monotonic() + int(spec.get("wait_options_ms", 3000)) / 1000
        while True:
            opts = loc.evaluate(pmform.OPTIONS_JS) if not vehicle or loc.is_visible() else []
            if vehicle:
                found = pmform.match_name(opts, cands)
                match = found[0] if found else None
            else:
                match = next((v for c in cands for v, label in opts
                              if v == c or _norm(c) and _norm(c) in (_norm(v), _norm(label))), None)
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

    # ---------- výsledok odoslania ----------
    def _landing(self, page, watch: _Watch, form_url: str) -> dict:
        watch.read_replies()
        info = page.evaluate(LANDING_JS)
        info["links"] = {**dict(info["links"]), **watch.links}
        info.update(form=form_url, origin="://".join(urlsplit(page.url)[:2]))
        return info

    def _new_photo(self, landing: dict, before: set[str], plate: str) -> str:
        """Odkaz na práve pridanú fotku. Musí pribudnúť po odoslaní a niesť rovnakú ŠPZ alebo byť jediný."""
        path = urlsplit(landing["url"]).path
        if re.fullmatch(r"/[a-z]{2}/nomer\d+/?", path, re.I):
            return landing["url"].split("?")[0].split("#")[0]
        fresh = {p: text for p, text in landing["links"].items() if p not in before}
        same = [p for p, text in fresh.items() if plate and plate in plates.normalize(text)]
        best = same or (list(fresh) if len(fresh) == 1 else [])
        return landing["origin"] + max(best, key=lambda p: int(re.search(r"\d+", p)[0])) if best else ""

    def _success(self, page, landing: dict | None = None, plate: str = "") -> bool:
        up = cfg["upload"]
        url = page.url.split("#")[0]
        succ_sel = up.get("success_selector") or ""
        succ_re = up.get("success_url_regex") or ""
        if succ_sel or succ_re:
            return bool((succ_re and re.search(succ_re, url)) or
                        (succ_sel and page.locator(succ_sel).filter(visible=True).count()))
        if re.fullmatch(r"/[a-z]{2}/nomer\d+/?", urlsplit(url).path, re.I):
            return True
        return bool(landing and learning.is_success(landing, landing["form"], landing["origin"], plate))

    def _page_error(self, page) -> str:
        selector = cfg["upload"].get("error_selector")
        if not selector:
            return ""
        texts = page.locator(selector).filter(visible=True).all_inner_texts()
        return next((t.strip() for t in texts if t.strip()), "")

    def _read_form(self, page) -> dict | None:
        """Voľby vo formulári. Poslednú podobu pošle stránka sama pri odoslaní, toto je záloha pre prípad, že sa to nepodarí."""
        try:
            pmform.report_submit(page)
            return pmform.snapshot(page)
        except Exception:  # noqa: BLE001
            return None

    def _await_result(self, page, row: dict, form_url: str, manual: bool, watch: _Watch, before: set[str]) -> tuple[str, dict]:
        """Počká na výsledok a vráti (adresa novej fotky, podoba stránky). Nejasný výsledok vyhodí ako výnimku.

        Keď stránku po ručnom odoslaní nástroj nepozná, opýta sa používateľa a odpoveď použije aj nabudúce.
        """
        timeout = float(cfg["upload"].get("submit_timeout_s", 120))
        plate, name = plates.normalize(row.get("plate")), plates.pretty(row.get("plate_country"), row.get("plate"))
        origin, start = urlsplit(form_url)[:2], form_url.split("#")[0]
        sent_at = None if manual else time.monotonic()
        left_at = landing = asked = None
        reported, turn = "", 0
        self._answer = None
        while True:
            self._wait(page, 350)
            self._check_want()
            if page.is_closed():
                if watch.sent or self.question or (watch.any and not manual):
                    raise _Unclear("Okno prehliadača bolo zatvorené počas odosielania.", landing)
                raise NotSent("Okno ste zavreli pred odoslaním. Fotka ostala v poradí.")
            if self._dialog:
                continue  # Kým je otvorené hlásenie webu, stránka neodpovedá.
            turn += 1
            url = page.url.split("#")[0]
            left = url != start
            if self._has_challenge(page):
                if not self.message.startswith("Objavilo sa overenie"):
                    self._set("waiting_user", "Objavilo sa overenie. Dokončite ho v prehliadači.")
                    self._attention()
                sent_at = left_at = None
                continue
            if urlsplit(url)[:2] != origin or self._needs_login(page):
                reason = ("Spojenie s webom sa prerušilo." if url.startswith("chrome-error:") else
                          "Prehliadač opustil formulár alebo vyžaduje prihlásenie.")
                if manual and not watch.sent:
                    raise NotSent(reason + " Fotka ostala v poradí.")
                raise _Unclear(reason, landing)
            if left and not watch.any:
                raise NotSent("Opustili ste formulár pred odoslaním. Fotka ostala v poradí.")
            editing = manual and not left and not watch.sent
            if not left and not watch.sent and turn % 2:
                self._form = self._read_form(page) or self._form
            if editing and not watch.transfer:
                continue  # Používateľ ešte kontroluje formulár.

            error = self._page_error(page)
            if error and not editing:
                raise FormError("Stránka hlási chybu: " + error[:300])
            if error and error != reported:
                reported = error
                self._log(f"Web hlási: {error[:200]}")
            now = time.monotonic()
            sent_at = sent_at or now
            if not watch.any:
                if now - sent_at > timeout:
                    raise TimeoutError("Po odoslaní sa nepotvrdil úspech (časový limit).")
                continue
            try:
                page.wait_for_load_state("domcontentloaded", timeout=8000)
                landing = self._landing(page, watch, form_url)
            except Exception:  # noqa: BLE001 - stránka sa práve prekresľuje
                continue
            link = self._new_photo(landing, before, plate)
            confirmed = link and plate in plates.normalize(landing["links"].get(urlsplit(link).path, ""))
            if self._success(page, landing, plate) or confirmed or (link and urlsplit(link).path in watch.links):
                self._close_question(page)
                return link or landing["url"].split("?")[0], landing
            if self._answer is not None:
                answer, self._answer = self._answer, None
                self._close_question(page)
                if answer:
                    learning.learn_success(row | {"landing": landing})
                    return link or landing["url"], landing
                if not editing:
                    raise FormError("Označili ste, že sa fotka nenahrala. Skontrolujte údaje a skúste znova.")
                watch.transfer = False
                continue
            left_at = (left_at or now) if left else None
            if not manual:
                # Stránka môže po krátkom hlásení presmerovať na fotku.
                if left and now - left_at > 4:
                    raise _Unclear("Stránka sa zmenila, ale nahratie sa nepotvrdilo.", landing)
                if now - sent_at > timeout:
                    raise _Unclear("Po odoslaní sa nepotvrdil úspech (časový limit).", landing)
            elif (left and now - left_at > 1 or not left and now - sent_at > 3) and asked != url:
                first, asked = asked is None, url
                self.question = {"id": row["id"], "plate": name, "url": landing["url"], "title": landing["title"],
                                 "alerts": landing["alerts"][:2]}
                self._panel(page, {"title": "Nahrala sa táto fotka?", "plate": name, "position": self._position(),
                                   "buttons": [["Áno, nahrala", "yes", True], ["Nie", "no", False]]})
                if first:
                    self._set("waiting_user", f"Nahrala sa fotka #{row['id']} {name}? Odpovedzte v okne webu alebo tu.")
                    self._attention()

    def _close_question(self, page) -> None:
        if self.question:
            self.question = None
            self._panel(page, None)

    def _position(self) -> str:
        if self._run and self._run["total"] > 1:
            return f"{self._run['done'] + 1} / {self._run['total']}"
        return ""

    # ---------- rýchlosť ----------
    def _counts(self) -> tuple[int, int]:
        h = (datetime.now() - timedelta(hours=1)).isoformat(timespec="seconds")
        d = (datetime.now() - timedelta(days=1)).isoformat(timespec="seconds")
        r = db.q1("SELECT SUM(ts>=?) h, SUM(ts>=?) d FROM upload_log WHERE status IN ('done','check')", (h, d)) or {}
        return int(r.get("h") or 0), int(r.get("d") or 0)

    def _rate_wait(self) -> tuple[float, str]:
        """Odstup a limity platia pre automatické odosielanie. Ručné tempo určuje používateľ."""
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

    def _idle(self, ms: int) -> None:
        self._check_want()
        if self._page is not None:
            self._wait(self._page, ms)
        else:
            time.sleep(ms / 1000)

    def _keep_pace(self) -> bool:
        """Počká na odstup a limity. Zmena tempa v nastaveniach sa prejaví hneď. Vráti, či sa čakalo."""
        waited = False
        while (found := self._rate_wait())[0] > 0:
            wait, why = found
            if not waited:
                self._set("waiting_rate", f"Ďalšia fotka sa odošle o {int(wait)} s ({why}).")
            waited, self.next_at = True, time.time() + wait
            self._idle(500)
        self.next_at = None
        if waited:
            self._set("running", "Pokračujem v nahrávaní.")
        return waited

    # ---------- príprava súboru ----------
    def _payload(self, row: dict, expect: dict | None = None) -> dict:
        """Do prehliadača odovzdá pripravenú kópiu z pamäte, nikdy cestu k pôvodnému alebo staršiemu súboru."""
        src = Path(row["src_path"])
        if not src.is_file():
            raise FormError(f"Súbor neexistuje: {src}")
        data = src.read_bytes()
        if row.get("sha256") and hashlib.sha256(data).hexdigest() != row["sha256"] or expect and not row.get("sha256"):
            raise FormError("Obsah fotky sa zmenil. Znova ju načítajte a skontrolujte.")
        data = photo.prepare(row, data)
        self._check_want()
        if expect and (_edited(row, db.get(row["id"])) or _rules(expect) != _rules(cfg["upload"])):
            raise FormError("Od schválenia sa zmenili údaje fotky alebo nastavenia nahrávania.")
        name = ascii_fold(plates.normalize(row.get("plate"))) or f"foto-{row['id']}"
        return {"name": f"{name}.jpg", "mimeType": "image/jpeg", "buffer": data}

    # ---------- príkazy ----------
    def _do_login(self) -> None:
        page = self._page_get()
        page.goto(self._url(cfg["upload"]["login_path"]), wait_until="domcontentloaded", timeout=60000)
        self._wait_user(page, "Prihláste sa na PlatesMania v otvorenom okne prehliadača. Prihlásenie sa zapamätá.",
                        lambda: self._has_challenge(page) or self._needs_login(page), timeout_s=900)
        self._set("idle", "Prihlásenie zistené. Môžete nahrávať.")

    def _do_inspect(self, country: str | None = None) -> None:
        page = self._page_get()
        self._set("running", "Otváram formulár na preskúmanie…")
        sample = {} if country else self._pick_row(None) or {}
        country = country or sample.get("plate_country") or "SK"
        self._goto_add(page)
        selected = self._country_step(page, country)
        self._wait(page, 900)
        self._check_origin(page)
        dump = page.evaluate(FORM_DUMP_JS)
        dump["country"] = country if selected else ""
        dump["ts"] = db.now()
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
        self._open_form(page, row.get("plate_country"))
        todo = self._fill(page, row, self._payload(row), trial=True)
        self._panel(page, {"title": "Skúška. Formulár neodosielajte." if not todo else "Skúška. Overte:", "todo": todo,
                           "plate": plates.pretty(row.get("plate_country"), row.get("plate")), "buttons": []})
        self._set("idle", "Formulár je pripravený na kontrolu. Aplikácia neklikla na Odoslať." +
                  (f" Upozornenia: {'; '.join(t['text'] for t in todo)}" if todo else ""))

    def _queue(self, only: list[int] | None = None) -> list[int]:
        """Fotky, ktoré čakajú na odoslanie, v poradí. Tie, ktoré sa práve čítajú znova, vynechá."""
        rows = db.q("SELECT id FROM photos WHERE upload_status='queued' AND upload_error IS NOT ? ORDER BY taken_at, id",
                    (db.BATCH_MARKER,))
        ready = [r["id"] for r in rows if not jobs.waits(r["id"])]
        return [pid for pid in only if pid in ready] if only else ready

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
            if _rules(self._batch_upload) != _rules(cfg["upload"]):
                raise FormError("Nastavenia nahrávania sa zmenili. Dávka bola zastavená.")
            self._keep_pace()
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

    def _run_queue(self, only: list[int] | None = None, resume: bool = False) -> None:
        if resume and self._run:
            only = self._run.get("only")
        else:
            self._run = {"done": 0, "total": len(self._queue(only)), "only": only}
        run = self._run
        self._set("running", "Nahrávanie spustené.")
        while True:
            self._check_want()
            ids = self._queue(only)
            if not ids and cfg["upload"]["auto_submit"] and not only and jobs.busy():
                # Automatika pokračuje s fotkami, ktoré sa medzitým rozpoznajú a schvália.
                if self.state != "waiting_rate":
                    self._set("waiting_rate", "Čakám na ďalšie rozpoznané fotky…")
                self._idle(1500)
                continue
            if not ids:
                done, self._run = run["done"], None
                self._set("idle", f"Hotovo. Nahrané fotky: {done}." if done else
                          "Zatiaľ nič nečaká. V Pracovni schváľte fotku na nahratie.")
                return
            if cfg["upload"]["auto_submit"] and self._keep_pace():
                continue  # Počas čakania mohla fotka z poradia vypadnúť.
            run["total"] = run["done"] + len(ids)  # Počas nahrávania môžu pribudnúť ďalšie schválené fotky.
            self._upload_one(self._page_get(), db.get(ids[0]))
            run["done"] += (db.get(ids[0]) or {}).get("upload_status") == "done"

    def _upload_one(self, page, row: dict, *, batch: bool = False) -> None:
        pid = row["id"]
        snapshot = row
        if not db.x("UPDATE photos SET upload_status='uploading', upload_error=CASE WHEN ? THEN upload_error END "
                    "WHERE id=? AND upload_status='queued'", (batch, pid)):
            return  # Medzitým bola fotka odobratá z fronty.
        self._skip = False
        self._notices, self._form, self._dialog, self.todo = [], None, None, []
        self.current_id = pid
        up = self._batch_upload if batch else cfg["upload"]
        auto = batch or up["auto_submit"]
        attempted = False
        watch: _Watch | None = None
        landing: dict | None = None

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
                if _edited(snapshot | {"upload_status": "uploading"}, row):
                    raise FormError("Údaje fotky sa od schválenia zmenili.")
                if not row.get("make") or not row.get("model") or row.get("plate_alt"):
                    raise FormError("Skontrolujte vozidlo a alternatívne čítanie ŠPZ.")
            if row.get("sha256") and db.q1("""SELECT id FROM photos WHERE id<>? AND sha256=?
                            AND upload_status IN ('done','check','uploading') LIMIT 1""", (pid, row["sha256"])):
                raise FormError("Rovnaká fotka už bola odoslaná alebo čaká na overenie.")
            if not row.get("plate") or not row.get("plate_country") or row["review"] != "ok":
                raise FormError("Skontrolujte ŠPZ, krajinu a stav schválenia fotky.")
            if batch and row["dup_kind"] in ("exact", "similar"):
                raise FormError("Fotka je označená ako duplicita. Skontrolujte ju pred nahrávaním.")
            row = rules.ensure(row)
            for problem in rules.blocking(row)[:1]:
                raise FormError(f"{problem['text']}. {problem['hint']}")
            file = (lambda: self._payload(row, up)) if batch else self._payload(row)
            self._check_want()
            self._set("running", f"Otváram formulár pre fotku #{pid}…")
            self._open_form(page, row["plate_country"])
            self._check_want()
            self._check_origin(page)
            form_url = page.url
            before = {path for path, _ in page.evaluate(LANDING_JS)["links"]}
            watch = _Watch(page)
            self._set("running", f"Vypĺňam údaje fotky #{pid}…")
            todo = self._fill(page, row, file, trial=batch, batch=batch, alone=auto, remember=remember if auto else None)
            self._check_want()
            self._check_origin(page)
            todo += [{"text": f"web hlási: {text}", "selector": ""} for text in self._notices]
            if batch and not todo and self._has_challenge(page):
                self._wait_user(page, "Dokončite overenie v prehliadači.",
                                lambda: self._has_challenge(page) and not watch.sent)
                self._check_origin(page)
            if _edited(row, db.get(pid)) or _rules(up) != _rules(cfg["upload"]):
                raise FormError("Počas vypĺňania sa zmenili údaje alebo nastavenia. Skontrolujte ich a skúste znova.")
            if auto and (page.url != form_url or watch.sent):
                raise FormError("Stránka sa zmenila alebo odoslanie začalo počas vypĺňania.")
            form_url = page.url
            if self._success(page):
                raise FormError("Podmienka úspechu je splnená už pred odoslaním. Skontrolujte nastavenia.")
            if self._has_challenge(page):
                todo.append({"text": "vyriešte CAPTCHA", "selector": ""})
            btn = None
            if auto and not todo:
                btn = self._submit_button(page).filter(visible=True)
                if btn.count() != 1:
                    todo.append({"text": "skontrolujte tlačidlo odoslania", "selector": ""})
                elif not btn.evaluate("""el => {
                    if (!el.form || el.disabled || el.form.querySelector(':invalid')) return false;
                    const target = new URL(el.hasAttribute('formaction') ? el.formAction : el.form.action, document.baseURI);
                    return target.origin === location.origin && (el.formMethod || el.form.method) === 'post' &&
                        Array.from(el.form.elements).some(e => e.type === 'file' && e.files.length);
                }"""):
                    todo.append({"text": "skontrolujte povinné polia a cieľ formulára", "selector": ""})
            if batch and todo:
                raise FormError("; ".join(t["text"] for t in todo))
            for key, loc, value in fields if not todo else []:
                if loc.evaluate(read_field, timeout=1500) != value:
                    raise FormError(f"Pole „{key}“ sa počas vypĺňania zmenilo.")
            manual = not auto or bool(todo)
            self._check_want()
            if manual:
                self._manual = True
                self.todo = todo
                name = plates.pretty(row["plate_country"], row["plate"])
                self._panel(page, {"title": "Skontrolujte a doplňte:" if todo else "Údaje sú vyplnené. Skontrolujte ich a kliknite na Upload.",
                                   "todo": todo, "plate": name, "position": self._position(),
                                   "buttons": [["Preskočiť", "skip", False], ["Pozastaviť", "pause", False]]})
                self._form = self._read_form(page)
                self._set("waiting_user", f"#{pid} {name} je pripravená. Skontrolujte formulár a kliknite na Upload.")
                self._attention()
            else:
                if watch.sent:
                    raise FormError("Odoslanie už začalo počas vypĺňania.")
                self._form = self._read_form(page)
                attempted = True
                btn.click(timeout=5000)
            url, landing = self._await_result(page, row, form_url, manual, watch, before)
            self._finish(row, url, landing)
        except (Stop, Pause, Skip) as e:
            if attempted or watch and watch.sent:
                self._mark_uncertain(pid, "Nahrávanie bolo prerušené.", pause=not batch, landing=landing)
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
                self._set("running", f"#{pid} preskočené.")
            else:
                db.update(pid, upload_status="queued")
                raise
        except NotSent as e:
            if batch or attempted:
                self._mark_uncertain(pid, str(e), pause=False) if attempted else self._batch_review(pid, str(e))
                return
            db.update(pid, upload_status="queued")
            raise Pause(f"Pozastavené. {e}") from e
        except Exception as e:  # noqa: BLE001
            msg = _explain(e)
            landing = getattr(e, "landing", None)
            sent = attempted or isinstance(e, _Unclear) or bool(watch and watch.sent)
            if batch:
                self._mark_uncertain(pid, msg, pause=False, landing=landing) if sent else self._batch_review(pid, msg)
                return
            if not isinstance(e, FormError) and sent:
                self._mark_uncertain(pid, msg, landing=landing)
            db.update(pid, upload_status="failed", upload_error=msg)
            db.log_upload(pid, "failed", msg)
            raise Pause(f"Pozastavené. Fotka #{pid}: {msg}") from e
        finally:
            self._manual = False
            if self._dialog:
                try:
                    self._dialog.dismiss()
                except Exception:  # noqa: BLE001 - dialóg už zatvoril používateľ
                    pass
                self._dialog = None
            self.current_id = None
            self.todo = []
            if watch:
                watch.close()

    def _finish(self, row: dict, url: str, landing: dict | None) -> None:
        pid = row["id"]
        changes = learning.learn_form(row, self._form)
        if changes:
            self._log(f"#{pid}: údaje opravené vo formulári sa uložili ({', '.join(sorted(changes))}).")
        db.update(pid, upload_status="done", uploaded_at=db.now(), upload_url=url, upload_error=None,
                  landing=json.dumps(landing, ensure_ascii=False) if landing else None, **changes)
        db.log_upload(pid, "done", url)
        self._set("running", f"✔ #{pid} {plates.pretty(row.get('plate_country'), changes.get('plate') or row.get('plate'))} nahrané.")

    def _mark_uncertain(self, pid: int, reason: str, *, pause: bool = True, landing: dict | None = None) -> None:
        msg = f"{reason} Overte na PlatesMania, či sa fotka nahrala."
        if db.x("UPDATE photos SET upload_status='check', upload_error=?, updated_at=?, landing=? "
                "WHERE id=? AND upload_status='uploading'",
                (msg, db.now(), json.dumps(landing, ensure_ascii=False) if landing else None, pid)):
            db.log_upload(pid, "check", msg + (f" {landing['url']}" if landing else ""))
        if pause:
            raise Pause(f"Pozastavené. Fotka #{pid}: {msg}")
        self._set("running", f"#{pid} na overenie. {msg}")


class _Unclear(RuntimeError):
    """Nejasný výsledok s podobou stránky, podľa ktorej sa nástroj neskôr naučí rozpoznať úspech."""

    def __init__(self, message: str, landing: dict | None) -> None:
        super().__init__(message)
        self.landing = landing


def _explain(exc: Exception) -> str:
    """Zrozumiteľná správa namiesto technického výpisu prehliadača."""
    text = str(exc)
    if "ERR_INTERNET_DISCONNECTED" in text or "ERR_NAME_NOT_RESOLVED" in text or "ERR_CONNECTION" in text:
        return "Web PlatesMania je nedostupný. Skontrolujte pripojenie na internet."
    if "Executable doesn't exist" in text:
        return "Chýba prehliadač na nahrávanie. Spustite aplikáciu cez start.bat, doinštaluje sa."
    if "ProcessSingleton" in text or "user data directory is already in use" in text:
        return "Okno prehliadača z predošlého spustenia je stále otvorené. Zatvorte ho a skúste znova."
    if type(exc).__name__ == "TimeoutError" and "Timeout" in text:
        return "Stránka neodpovedala včas. Skúste znova."
    return re.sub(r"\s+", " ", text.split("Call log:")[0]).strip()[:500] or type(exc).__name__


uploader = Uploader()
