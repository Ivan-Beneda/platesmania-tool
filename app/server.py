"""Webový server (FastAPI) – lokálne rozhranie na http://127.0.0.1:8765"""
from __future__ import annotations

import io
import json
import re
import subprocess
import sys
import threading
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps

from . import automation, countries, db, duplicates, exporter, lmstudio, recognize, scanner
from .config import cfg
from .jobs import jobs
from .uploader import uploader

STATIC = Path(__file__).parent / "static"
_work_lock = threading.Lock()


@asynccontextmanager
async def lifespan(_app):
    db.init()
    yield
    uploader.shutdown()


app = FastAPI(title="PlatesMania Tool", lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


@app.middleware("http")
async def local_requests(request: Request, call_next):
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and origin != str(request.base_url).rstrip("/"):
        return JSONResponse({"detail": "Požiadavka musí pochádzať z miestnej aplikácie."}, status_code=403)
    return await call_next(request)


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


# ---------------- stav ----------------
@app.get("/api/status")
def status():
    return {"job": jobs.status(), "busy": jobs.busy(), "stats": db.stats(), "upload": uploader.status()}


@app.post("/api/shutdown")
def shutdown(request: Request):
    if request.headers.get("origin") != str(request.base_url).rstrip("/") or not hasattr(app.state, "server"):
        raise HTTPException(403, "Server možno vypnúť len z aplikácie.")
    if jobs.busy() or uploader.batch_active() or uploader.state in ("running", "waiting_user", "waiting_rate"):
        raise HTTPException(409, "Najprv ukončite spracovanie fotiek alebo nahrávanie.")
    app.state.server.should_exit = True
    return {"ok": True}


@app.get("/api/countries")
def get_countries():
    return countries.options()


@app.get("/api/makes")
def makes():
    rows = db.q("SELECT make, model, COUNT(*) n FROM photos WHERE make<>'' GROUP BY make, model ORDER BY n DESC LIMIT 2000")
    mk: dict[str, set] = {}
    for r in rows:
        mk.setdefault(r["make"], set()).add(r["model"] or "")
    return {k: sorted(v - {""}) for k, v in mk.items()}


# ---------------- úlohy ----------------
def _start(name, fn, *a, **kw):
    with _work_lock:
        if uploader.batch_active() or uploader.state in ("running", "waiting_user", "waiting_rate"):
            raise HTTPException(409, "Najprv dokončite alebo zastavte nahrávanie.")
        if kw.get("publish") and uploader.state == "paused":
            raise HTTPException(409, "Najprv zastavte alebo dokončite pozastavené nahrávanie.")
        if not jobs.start(name, fn, *a, **kw):
            raise HTTPException(409, "Už beží iná úloha – počkajte alebo ju zrušte.")
    return {"ok": True}


@app.get("/api/automation/hardware")
def hardware():
    return automation.hardware()


@app.get("/api/automation/result/{pid}")
def suggestion(pid: int):
    return getattr(jobs.current, "details", {}).get(pid, {})


@app.get("/api/automation/focus")
def focus(pid: int):
    return {"index": db.q1("SELECT COUNT(*) n FROM photos WHERE id < ?", (pid,))["n"]}


@app.post("/api/automation")
def automate(body: dict = Body(...), request: Request = None):
    mode = body.get("mode")
    publish = body.get("publish", False)
    if type(publish) is not bool or (publish and "folder" not in body):
        raise HTTPException(400, "Automaticky možno nahrať len výslovne vybraný priečinok.")
    if publish:
        if (request is None or request.url.hostname not in ("localhost", "127.0.0.1", "::1") or
                request.headers.get("origin") != str(request.base_url).rstrip("/")):
            raise HTTPException(403, "Nahrávanie spustite z miestnej aplikácie.")
        target = urlsplit(cfg["upload"]["base_url"])
        if (target.hostname not in ("localhost", "127.0.0.1", "::1") and
                (target.scheme != "https" or target.hostname not in ("platesmania.com", "www.platesmania.com"))):
            raise HTTPException(400, "Automatické nahrávanie vyžaduje stránku PlatesMania.")
    if mode not in ("local", "ai"):
        raise HTTPException(400, "Vyberte režim spracovania.")
    if sum(k in body for k in ("ids", "folder", "files", "incomplete")) != 1:
        raise HTTPException(400, "Vyberte fotku, súbory, priečinok alebo nedokončené fotky.")
    if "incomplete" in body and body["incomplete"] is not True:
        raise HTTPException(400, "Neplatný výber.")
    ids = _checked_ids(body["ids"]) if "ids" in body else None
    files = body.get("files")
    if "files" in body and (not isinstance(files, list) or not files or
                            any(not isinstance(p, str) or Path(p).suffix.lower() not in scanner.EXTS
                                or not Path(p).is_file() for p in files)):
        raise HTTPException(400, "Vyberte existujúce obrázky.")
    folder = body.get("folder", "")
    if "folder" in body and (not isinstance(folder, str) or not folder.strip() or not Path(folder).is_dir()):
        raise HTTPException(400, "Vyberte existujúci priečinok.")
    if "recursive" in body and ("folder" not in body or type(body["recursive"]) is not bool):
        raise HTTPException(400, "Neplatná voľba podpriečinkov.")
    name = "Počítač + AI" if mode == "ai" else "Lokálne spracovanie"
    return _start("Priečinok → PlatesMania" if publish else name, automation.run,
                  mode, ids, folder, files, body.get("recursive", True), publish=publish)


@app.post("/api/pick-files")
def pick_files():
    types = " ".join("*" + x for x in sorted(scanner.EXTS))
    code = ("import json, tkinter as t, tkinter.filedialog as f; "
            "r=t.Tk(); r.withdraw(); r.attributes('-topmost', True); "
            f"print(json.dumps(f.askopenfilenames(title='Vyberte fotky', filetypes=[('Fotky','{types}')])) )")
    try:
        out = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True,
                             encoding="utf-8", timeout=600, check=True)
        return {"files": json.loads(out.stdout) or []}
    except (subprocess.SubprocessError, ValueError):
        raise HTTPException(500, "Výber fotiek sa neotvoril. Použite priečinok v časti Import.")


@app.post("/api/pick-folder")
def pick_folder():
    code = ("import tkinter as t, tkinter.filedialog as f; r=t.Tk(); r.withdraw(); r.attributes('-topmost', True); "
            "print(f.askdirectory(title='Vyberte priečinok s fotkami') or '')")
    try:
        out = subprocess.run([sys.executable, "-X", "utf8", "-c", code], capture_output=True, encoding="utf-8", timeout=600)
        if out.returncode:
            raise RuntimeError("Výber priečinka sa neotvoril. Vložte cestu k fotkám priamo do poľa.")
        return {"folder": out.stdout.strip()}
    except Exception as e:  # noqa: BLE001
        raise HTTPException(500, str(e))


@app.post("/api/scan")
def scan(body: dict = Body(...)):
    folder = (body.get("folder") or "").strip().strip('"')
    if not folder or not Path(folder).is_dir():
        raise HTTPException(400, "Zadajte existujúci priečinok.")
    return _start("Načítanie fotiek", scanner.scan, folder, bool(body.get("recursive", True)))


@app.post("/api/analyze")
def analyze(body: dict = Body(default={})):
    if body.get("scope") == "ids":
        _checked_ids(body.get("ids"))
    if body.get("scope", "new") not in ("new", "all", "lm_missing", "ids"):
        raise HTTPException(400, "Neznámy výber fotiek.")
    return _start("Rozpoznávanie", recognize.analyze, body.get("scope", "new"), body.get("ids"),
                  True, body.get("use_lm"))


@app.post("/api/duplicates")
def dups():
    return _start("Hľadanie duplicít", duplicates.find)


@app.post("/api/export")
def export(body: dict = Body(default={})):
    return _start("Export kópií", exporter.export, bool(body.get("only_approved")), bool(body.get("include_dups")),
                  bool(body.get("overwrite")))


@app.post("/api/job/cancel")
def cancel():
    jobs.cancel()
    return {"ok": True}


# ---------------- fotky ----------------
@app.get("/api/photos")
def photos(view: str = "all", q: str = "", page: int = 0, size: int = 48, sort: str = "id"):
    where, params = db.build_where({"view": view, "q": q})
    order = {"id": "id", "date": "taken_at, id", "plate": "plate, id", "conf": "COALESCE(plate_conf,0), id"}.get(sort, "id")
    total = db.q1(f"SELECT COUNT(*) n FROM photos WHERE {where}", params)["n"]
    rows = db.q(f"SELECT * FROM photos WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?", [*params, size, page * size])
    for r in rows:
        r.pop("plates_json", None)
    return {"total": total, "rows": rows}


@app.get("/api/photos/{pid}")
def photo(pid: int):
    r = db.get(pid)
    if not r:
        raise HTTPException(404)
    return r


def _edits(body: dict, row: dict | None = None) -> dict:
    allowed = {"plate", "plate_country", "make", "model", "taken_at", "lat", "lon", "place",
               "region", "loc_country", "description", "review", "note"}
    if not isinstance(body, dict) or not body or set(body) - allowed:
        raise HTTPException(400, "Vyberte platné polia fotky.")
    upd = dict(body)
    for key in set(upd) - {"lat", "lon"}:
        if upd[key] is not None and not isinstance(upd[key], str):
            raise HTTPException(400, f"Neplatná hodnota poľa {key}.")
    if "review" in upd and upd["review"] not in ("ok", "skip", "pending"):
        raise HTTPException(400, "Neplatný stav kontroly.")
    if "lat" in upd or "lon" in upd:
        lat, lon = upd.get("lat"), upd.get("lon")
        if not ({"lat", "lon"} <= upd.keys() and ((lat is None and lon is None) or
                (type(lat) in (int, float) and type(lon) in (int, float) and -90 <= lat <= 90 and -180 <= lon <= 180))):
            raise HTTPException(400, "Zadajte obe GPS súradnice v platnom rozsahu.")
    if "plate" in upd:
        upd["plate"] = "".join(ch for ch in (upd["plate"] or "").upper() if ch.isalnum())
        if row is None or upd["plate"] != (row.get("plate") or ""):
            upd["plate_conf"] = 1.0 if upd["plate"] else 0.0
        upd["plate_alt"] = None
    for key in ("plate_country", "loc_country"):
        if key in upd:
            upd[key] = (upd[key] or "").strip().upper() or None
            if upd[key] and not re.fullmatch("[A-Z]{2}", upd[key]):
                raise HTTPException(400, "Vyberte krajinu zo zoznamu.")
    if "plate_country" in upd:
        upd["country_conf"] = 1.0 if upd["plate_country"] else 0.0
    if "taken_at" in upd:
        try:
            upd["taken_at"] = datetime.fromisoformat(upd["taken_at"]).isoformat(timespec="seconds") if upd["taken_at"] else None
        except ValueError:
            raise HTTPException(400, "Neplatný dátum fotenia.")
        upd["date_src"] = "manual" if upd["taken_at"] else None
    if "make" in upd or "model" in upd:
        upd["car_src"] = "manual"
    return upd


@app.patch("/api/photos/{pid}")
def patch_photo(pid: int, body: dict = Body(...)):
    _allow_edits()
    r = db.get(pid)
    if not r:
        raise HTTPException(404)
    if r["upload_status"] == "uploading":
        raise HTTPException(409, "Práve nahrávanú fotku nemožno upraviť.")
    if r["upload_status"] == "queued" and uploader.batch_active():
        raise HTTPException(409, "Fotka už čaká v aktívnej dávke. Pred úpravou ju zastavte.")
    upd = _edits(body, r)
    if r["upload_status"] == "none" and upd.get("review") == "ok":
        upd["upload_error"] = None
    if r["upload_status"] == "queued" and _dequeue(upd):
        upd["upload_status"] = "none"
    db.update(pid, **upd)
    return db.get(pid)


def _allow_edits():
    if jobs.busy() and (jobs.current.phase or _publishing()):
        raise HTTPException(409, "Počkajte, kým sa dokončí spracovanie fotiek.")


def _publishing():
    return jobs.busy() and jobs.current.publishing


def _allow_queue_changes():
    if _publishing() or uploader.batch_active():
        raise HTTPException(409, "Najprv dokončite alebo zastavte automatické nahrávanie priečinka.")


def _dequeue(fields: dict) -> bool:
    return fields.get("review", "ok") != "ok" or any(k in fields and not fields[k] for k in ("plate", "plate_country"))


def _checked_ids(ids) -> list[int]:
    if not isinstance(ids, list) or not ids or not all(type(v) is int and v > 0 for v in ids):
        raise HTTPException(400, "Najprv vyberte fotky.")
    return ids


def _resolve_scope(body: dict) -> tuple[str, list]:
    if "ids" in body:
        return db.build_where({"ids": _checked_ids(body["ids"])})
    f = body.get("filter")
    if not isinstance(f, dict) or not f.get("view") or not isinstance(f.get("q", ""), str):
        raise HTTPException(400, "Vyberte fotky alebo zadajte filter.")
    return db.build_where(f)


@app.post("/api/photos/bulk")
def bulk(body: dict = Body(...)):
    """Hromadná zmena – napr. lokalita pre všetky fotky z jedného výletu."""
    _allow_edits()
    _allow_queue_changes()
    where, params = _resolve_scope(body)
    s = _edits(body.get("set"))
    s["updated_at"] = db.now()
    cols = ", ".join(f"{k}=?" for k in s)
    if _dequeue(s):
        cols += ", upload_status=CASE WHEN upload_status='queued' THEN 'none' ELSE upload_status END"
    n = db.x(f"UPDATE photos SET {cols} WHERE upload_status<>'uploading' AND ({where})", [*s.values(), *params])
    return {"updated": n}


@app.post("/api/photos/approve-confident")
def approve_confident():
    _allow_edits()
    _allow_queue_changes()
    r = cfg["recognition"]
    n = db.x("""UPDATE photos SET review='ok' WHERE review='pending' AND stage='analyzed' AND plate<>''
               AND COALESCE(upload_error,'')=''
               AND plate_country<>'' AND plate_conf>=? AND country_conf>=? AND (plate_alt IS NULL OR plate_alt='')
               AND (dup_kind IS NULL OR dup_kind='same_plate')""", (r["min_plate_conf"], max(0.8, r["min_country_conf"])))
    return {"updated": n}


def _img_path(r: dict) -> str:
    return r["src_path"]


@app.get("/api/photos/{pid}/thumb")
def thumb(pid: int):
    r = db.get(pid)
    if not r:
        raise HTTPException(404)
    tdir = cfg.data_dir / "thumbs"
    tdir.mkdir(exist_ok=True)
    tp = tdir / f"{pid}.jpg"
    if not tp.exists():
        try:
            with Image.open(_img_path(r)) as im:
                im.draft("RGB", (640, 640))
                im = ImageOps.exif_transpose(im).convert("RGB")
                im.thumbnail((420, 420))
                im.save(tp, "JPEG", quality=80)
        except Exception:  # noqa: BLE001
            raise HTTPException(404)
    return FileResponse(tp, headers={"Cache-Control": "max-age=86400"})


@app.get("/api/photos/{pid}/image")
def image(pid: int, max: int = 1800):  # noqa: A002
    r = db.get(pid)
    if not r:
        raise HTTPException(404)
    try:
        with Image.open(_img_path(r)) as im:
            im.draft("RGB", (max, max))
            im = ImageOps.exif_transpose(im).convert("RGB")
            im.thumbnail((max, max))
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=88)
    except Exception:  # noqa: BLE001
        raise HTTPException(404)
    return Response(buf.getvalue(), media_type="image/jpeg")


@app.get("/api/photos/{pid}/plate")
def plate_crop(pid: int):
    r = db.get(pid)
    if not r or not r.get("bbox"):
        raise HTTPException(404)
    x1, y1, x2, y2 = json.loads(r["bbox"])
    try:
        with Image.open(_img_path(r)) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            W, H = im.size
            pw, ph = (x2 - x1) * W, (y2 - y1) * H
            box = (max(0, int(x1 * W - pw * 0.15)), max(0, int(y1 * H - ph * 0.3)),
                   min(W, int(x2 * W + pw * 0.15)), min(H, int(y2 * H + ph * 0.3)))
            crop = im.crop(box)
            if crop.width < 360:
                f = 360 / max(1, crop.width)
                crop = crop.resize((360, max(1, int(crop.height * f))), Image.LANCZOS)
            buf = io.BytesIO()
            crop.save(buf, "JPEG", quality=90)
    except Exception:  # noqa: BLE001
        raise HTTPException(404)
    return Response(buf.getvalue(), media_type="image/jpeg", headers={"Cache-Control": "max-age=3600"})


# ---------------- nahrávanie ----------------
def _eligible() -> str:
    rule = "review='ok' AND plate<>'' AND plate_country<>'' AND stage NOT IN ('error','new')"
    if cfg["upload"]["skip_duplicates"]:
        rule += " AND (dup_kind IS NULL OR dup_kind='same_plate')"
    return rule


@app.post("/api/upload/enqueue")
def enqueue(body: dict = Body(default={})):
    _allow_queue_changes()
    mode = body.get("mode", "approved")
    if mode == "unqueue":
        return {"updated": db.x("UPDATE photos SET upload_status='none' WHERE upload_status='queued'")}
    if mode not in ("ids", "failed", "approved"):
        raise HTTPException(400, "Neplatný výber fronty.")
    where, params = _resolve_scope({"ids": body.get("ids")}) if mode == "ids" else ("1=1", [])
    statuses = "upload_status='failed'" if mode == "failed" else "upload_status IN ('none','skipped')"
    n = db.x(f"UPDATE photos SET upload_status='queued', upload_error=NULL WHERE {statuses} AND {_eligible()} AND {where}", params)
    return {"updated": n}


@app.post("/api/upload/resolve")
def resolve(body: dict = Body(...)):
    """Položky 'check' (prerušené počas odosielania) – používateľ potvrdí, či sa nahrali."""
    _allow_queue_changes()
    pid = body.get("id")
    if type(pid) is not int or type(body.get("done")) is not bool:
        raise HTTPException(400, "Vyberte fotku a výsledok overenia.")
    if body.get("done"):
        if not db.x("UPDATE photos SET upload_status='done', uploaded_at=?, upload_error=NULL WHERE id=? AND upload_status='check'", (db.now(), pid)):
            raise HTTPException(409, "Fotka už nečaká na overenie.")
        db.log_upload(pid, "done", "potvrdené ručne")
    else:
        if not db.x(f"UPDATE photos SET upload_status='queued', upload_error=NULL WHERE id=? AND upload_status IN ('failed','check') AND {_eligible()}", (pid,)):
            raise HTTPException(409, "Skontrolujte schválenie, ŠPZ, krajinu a stav fotky.")
    return {"ok": True}


@app.post("/api/upload/{cmd}")
def upload_cmd(cmd: str, body: dict = Body(default={})):
    if cmd not in ("login", "inspect", "test_fill", "start", "resume", "pause", "stop", "skip", "close"):
        raise HTTPException(400)
    with _work_lock:
        if _publishing() and cmd not in ("pause", "stop", "skip"):
            raise HTTPException(409, "Prebieha spracovanie priečinka.")
        if jobs.busy() and cmd in ("start", "resume", "test_fill"):
            raise HTTPException(409, "Počkajte na dokončenie spracovania.")
        if "manual_id" in body:
            queued = db.q("SELECT id FROM photos WHERE upload_status='queued' LIMIT 2")
            if (cmd not in ("start", "resume") or type(body["manual_id"]) is not int
                    or cfg["upload"]["auto_submit"] or queued != [{"id": body["manual_id"]}]):
                raise HTTPException(409, "Poradie alebo režim sa zmenili. Skontrolujte Nahrávanie.")
        if not uploader.command(cmd, country=body.get("country"), photo_id=body.get("photo_id"),
                                manual_id=body.get("manual_id")):
            raise HTTPException(409, "Príkaz teraz nie je dostupný. Skontrolujte stav nahrávania.")
    return {"ok": True}


@app.get("/api/upload/form")
def form_dump():
    return uploader.form_dump or {}


@app.get("/api/upload/sample")
def sample_photo():
    row = uploader._pick_row(None) or {}
    return {key: row.get(key) for key in ("id", "plate", "plate_country")}


@app.get("/api/upload/history")
def history(limit: int = 200):
    return db.q("""SELECT l.ts, l.status, l.message, l.photo_id, p.plate FROM upload_log l
                   LEFT JOIN photos p ON p.id=l.photo_id ORDER BY l.id DESC LIMIT ?""", (limit,))


# ---------------- nastavenia ----------------
@app.get("/api/config")
def get_config():
    return cfg.data


@app.put("/api/config")
def put_config(body: dict = Body(...)):
    if jobs.busy() or uploader.batch_active() or uploader.state in ("running", "waiting_user", "waiting_rate"):
        raise HTTPException(409, "Počkajte na dokončenie úlohy alebo pozastavte nahrávanie.")
    if body.get("data_dir", cfg["data_dir"]) != cfg["data_dir"]:
        raise HTTPException(400, "Priečinok databázy môžete zmeniť v config.json pri vypnutej aplikácii.")
    try:
        cfg.save(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return cfg.data


@app.post("/api/lmstudio/check")
def lm_test_url(body: dict = Body(...)):
    return lmstudio.check(body.get("url"))


@app.get("/api/lmstudio/check")
def lm_check():
    return lmstudio.check()


@app.exception_handler(Exception)
async def _err(_req, exc):
    return JSONResponse({"detail": str(exc)}, status_code=500)
