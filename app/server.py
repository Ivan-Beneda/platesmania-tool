"""Webový server (FastAPI) – lokálne rozhranie na http://127.0.0.1:8765"""
from __future__ import annotations

import io
import json
import mimetypes
import os
import re
import subprocess
import sys
import threading
import zlib
from collections import Counter
from contextlib import asynccontextmanager
from datetime import datetime
from pathlib import Path
from urllib.parse import urlsplit

from fastapi import Body, FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, JSONResponse, Response
from fastapi.staticfiles import StaticFiles
from PIL import Image, ImageOps

from . import (__version__, automation, countries, db, duplicates, exporter, learning, lmstudio, photo as copies, places,
               plates, pmform, renamer, rules, scanner)
from .config import cfg
from .jobs import jobs
from .uploader import TEMPO, uploader
from .values import site_text
from .watcher import watcher

STATIC = Path(__file__).parent / "static"
LOCAL = ("localhost", "127.0.0.1", "::1")
MAX_DROP = 120 * 1024 * 1024
_work_lock = threading.Lock()


@asynccontextmanager
async def lifespan(_app):
    db.init()
    threading.Thread(target=places.warm, daemon=True, name="places").start()
    watcher.start(lambda: not jobs.busy() and not uploader.batch_active(), _add_watched)
    yield
    watcher.stop()
    uploader.shutdown()


app = FastAPI(title="PlatesMania Tool", lifespan=lifespan)
# Windows môže mať pri .js v registri iný typ a prehliadač by moduly odmietol spustiť.
mimetypes.add_type("text/javascript", ".js")
mimetypes.add_type("text/css", ".css")
# Prehliadač si súbory verzie 1.0 z /static mohol uložiť, nové rozhranie má preto vlastnú adresu.
app.mount("/ui", StaticFiles(directory=STATIC), name="ui")


@app.middleware("http")
async def local_requests(request: Request, call_next):
    # Cudzia stránka môže nasmerovať vlastnú doménu na 127.0.0.1. Hlavička Host ju prezradí.
    if request.url.hostname not in LOCAL:
        return JSONResponse({"detail": "Aplikácia je dostupná iba na tomto počítači."}, status_code=403)
    # Odkaz z inej stránky smie aplikáciu iba otvoriť, nie ju vložiť do rámca ani čítať jej údaje.
    opened = request.url.path == "/" and request.headers.get("sec-fetch-dest") == "document"
    if not opened and request.headers.get("sec-fetch-site", "same-origin") not in ("same-origin", "none"):
        return JSONResponse({"detail": "Požiadavka musí pochádzať z miestnej aplikácie."}, status_code=403)
    origin = request.headers.get("origin")
    if request.method not in ("GET", "HEAD") and origin and origin != str(request.base_url).rstrip("/"):
        return JSONResponse({"detail": "Požiadavka musí pochádzať z miestnej aplikácie."}, status_code=403)
    response = await call_next(request)
    if request.url.path == "/" or request.url.path.startswith("/ui/"):
        response.headers["Cache-Control"] = "no-cache"  # Po aktualizácii nesmie zostať staré rozhranie.
    return response


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


# ---------------- stav ----------------
@app.get("/api/status")
def status():
    return {"version": __version__, "job": jobs.status(), "busy": jobs.busy(), "stats": db.stats(),
            "upload": uploader.status(), "watch": watcher.status()}


@app.post("/api/shutdown")
def shutdown(request: Request):
    if request.headers.get("origin") != str(request.base_url).rstrip("/") or not hasattr(app.state, "server"):
        raise HTTPException(403, "Server možno vypnúť len z aplikácie.")
    if jobs.busy() or uploader.batch_active() or uploader.busy():
        raise HTTPException(409, "Najprv ukončite spracovanie fotiek alebo nahrávanie.")
    app.state.server.should_exit = True
    return {"ok": True}


@app.get("/api/options")
def get_options():
    """Ponuky, ktoré sa počas behu nemenia."""
    return {"version": __version__, "countries": countries.options(), "kinds": plates.KINDS,
            "elsewhere": {code: names[1] for code, names in countries.ELSEWHERE.items()},
            "regional": sorted(plates.REGIONAL), "tags": pmform.TAGS, "ratios": [f"{a}:{b}" for a, b in rules.RATIOS]}


@app.get("/api/generations")
def generations(make: str = "", model: str = ""):
    """Generácie rovnakého auta z už nahraných fotiek."""
    return [r["generation"] for r in db.q("""SELECT generation FROM photos WHERE make=? AND model=? AND generation<>''
                                             GROUP BY generation ORDER BY COUNT(*) DESC LIMIT 12""", (make, model))]


@app.get("/api/places")
def find_places(q: str = ""):
    return places.search(q, cfg.get("home_country") or "")


@app.get("/api/places/recent")
def recent_places():
    """Miesta, ktoré používateľ nedávno zadal, aby ich pri sérii fotiek nevyhľadával znova."""
    return db.q("""SELECT place, region, loc_country, lat, lon FROM photos WHERE place<>'' AND lat IS NOT NULL
                   GROUP BY place, loc_country ORDER BY MAX(COALESCE(updated_at,'')) DESC LIMIT 5""")


@app.get("/api/places/missing")
def missing_places(by: str = ""):
    return places.groups(by, cfg.get("home_country") or "")


@app.post("/api/places/missing")
def fill_places(body: dict = Body(...)):
    """Miesto naraz pre všetky fotky z dňa alebo priečinka. Rozpoznávaniu neprekáža, to miesto nemení."""
    if _publishing() or uploader.batch_active():
        raise HTTPException(409, "Najprv dokončite alebo zastavte automatické nahrávanie priečinka.")
    if body.get("by") not in ("day", "folder"):
        raise HTTPException(400, "Vyberte dni alebo priečinky.")
    return {"updated": places.fill(body["by"], _place_choices(body.get("items")))}


@app.get("/api/makes")
def makes():
    rows = db.q("SELECT make, model, COUNT(*) n FROM photos WHERE make<>'' GROUP BY make, model ORDER BY n DESC LIMIT 2000")
    mk: dict[str, set] = {}
    for r in rows:
        mk.setdefault(r["make"], set()).add(r["model"] or "")
    for make, models in _catalog().items():
        mk.setdefault(make, set()).update(models)
    return {k: sorted(v - {""}) for k, v in mk.items()}


def _catalog() -> dict[str, list[str]]:
    path = Path(__file__).resolve().parents[1] / "data" / "models" / "vehicles.txt"
    if not path.is_file():
        return {}
    return {make: models for make, *models in (line.split("|") for line in path.read_text(encoding="utf-8").splitlines())}


# ---------------- úlohy ----------------
def _start(name, fn, *a, **kw):
    with _work_lock:
        # Bežné nahrávanie úlohe neprekáža, iba automatická dávka si vyžaduje prehliadač sama pre seba.
        if uploader.batch_active() or kw.get("publish") and (uploader.busy() or uploader.state == "paused"):
            raise HTTPException(409, "Najprv dokončite alebo zastavte nahrávanie.")
        if not jobs.start(name, fn, *a, **kw):
            raise HTTPException(409, "Už beží iná úloha. Počkajte alebo ju zrušte.")
    return {"ok": True}


def _add_watched(files: list[str]):
    _start("Nové fotky zo sledovaného priečinka", automation.run, "ai" if cfg["lmstudio"]["enabled"] else "local",
           files=files, sure=True)


@app.get("/api/automation/hardware")
def hardware():
    return automation.hardware()


def _consent():
    if not cfg["upload"]["auto_accepted"]:
        raise HTTPException(412, "Automatické odosielanie najprv potvrďte v Nastaveniach.")


@app.post("/api/automation")
def automate(body: dict = Body(...), request: Request = None):
    mode = body.get("mode")
    publish = body.get("publish", False)
    refresh = body.get("refresh", False)
    if type(publish) is not bool or type(refresh) is not bool or (publish and "folder" not in body):
        raise HTTPException(400, "Automaticky možno nahrať len výslovne vybraný priečinok.")
    if publish:
        if (request is None or request.url.hostname not in LOCAL or
                request.headers.get("origin") != str(request.base_url).rstrip("/")):
            raise HTTPException(403, "Nahrávanie spustite z miestnej aplikácie.")
        target = urlsplit(cfg["upload"]["base_url"])
        if target.hostname not in LOCAL and (target.scheme != "https" or
                                             target.hostname not in ("platesmania.com", "www.platesmania.com")):
            raise HTTPException(400, "Automatické nahrávanie vyžaduje stránku PlatesMania.")
        _consent()
    if mode not in ("local", "ai"):
        raise HTTPException(400, "Vyberte režim spracovania.")
    if sum(k in body for k in ("ids", "filter", "folder", "files", "scope")) != 1:
        raise HTTPException(400, "Vyberte fotky, priečinok alebo rozsah.")
    if "scope" in body and body["scope"] not in ("new", "all", "missing"):
        raise HTTPException(400, "Neznámy výber fotiek.")
    ids = automation.select(body["scope"]) if "scope" in body else None
    if "ids" in body or "filter" in body:
        where, params = _resolve_scope(body)
        ids = [r["id"] for r in db.q(f"SELECT id FROM photos WHERE {where} ORDER BY id", params)]
    files = body.get("files")
    if "files" in body and (not isinstance(files, list) or not files or
                            any(not isinstance(p, str) or Path(p).suffix.lower() not in scanner.EXTS
                                or not Path(p).is_file() for p in files)):
        raise HTTPException(400, "Vyberte existujúce obrázky.")
    folder = body.get("folder", "")
    if "folder" in body:
        folder = folder.strip().strip('"') if isinstance(folder, str) else ""
        if not folder or not Path(folder).is_dir():
            raise HTTPException(400, "Vyberte existujúci priečinok.")
    if "recursive" in body and ("folder" not in body or type(body["recursive"]) is not bool):
        raise HTTPException(400, "Neplatná voľba podpriečinkov.")
    where = _place_choices(body["places"]) if "folder" in body and body.get("places") else None
    name = "Priečinok → PlatesMania" if publish else "Rozpoznávanie s AI" if mode == "ai" else "Rozpoznávanie"
    return _start(name, automation.run, mode, ids, folder, files, body.get("recursive", True), publish=publish,
                  refresh=refresh, sure=ids is None or body.get("scope") == "new", where=where)


def _place_choices(items) -> dict[str, dict]:
    """Miesta vybraté pre priečinky alebo dni v podobe stĺpcov databázy."""
    if not isinstance(items, list) or not items or len(items) > 2000:
        raise HTTPException(400, "Vyberte aspoň jedno miesto.")
    out = {}
    for item in items:
        if not isinstance(item, dict) or not isinstance(item.get("key"), str) or not str(item.get("place") or "").strip():
            raise HTTPException(400, "Zadajte miesto.")
        known = ("place", "region", "loc_country", "lat", "lon") if item.get("lat") is not None else ("place",)
        found = _edits({k: item.get(k) for k in known})
        out[item["key"]] = {k: found.get(k) for k in places.COLUMNS}
    return out


@app.post("/api/folder")
def folder_info(body: dict = Body(...)):
    """Čo je v priečinku, ktorý sa ide pridať, s návrhom miesta pre každý podpriečinok s fotkami."""
    folder = str(body.get("folder") or "").strip().strip('"')
    if not folder or not Path(folder).is_dir():
        raise HTTPException(400, "Vyberte existujúci priečinok.")
    files = scanner.list_images(folder, body.get("recursive") is not False)
    known = {os.path.normcase(r["src_path"]) for r in db.q("SELECT src_path FROM photos")}
    fresh = [f for f in files if os.path.normcase(f) not in known]
    counts = Counter(str(Path(f).parent) for f in fresh)
    home = cfg.get("home_country") or ""
    root = str(Path(folder).resolve())
    return {"folder": root, "total": len(files), "fresh": len(fresh), "place": places.guess(root, home),
            "groups": [{"key": key, "name": str(Path(key).relative_to(root)), "count": n, "place": places.guess(key, home)}
                       for key, n in sorted(counts.items())][:400]}


def _dialog(code: str) -> str:
    """Systémové okno na výber. Beží v samostatnom procese, lebo tkinter potrebuje hlavné vlákno."""
    start = "import json, tkinter as t, tkinter.filedialog as f; r=t.Tk(); r.withdraw(); r.attributes('-topmost', True); "
    out = subprocess.run([sys.executable, "-X", "utf8", "-c", start + code], capture_output=True, encoding="utf-8",
                         timeout=600, check=True, creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0))
    return out.stdout


@app.post("/api/pick-files")
def pick_files():
    types = " ".join("*" + x for x in sorted(scanner.EXTS))
    try:
        out = _dialog(f"print(json.dumps(f.askopenfilenames(title='Vyberte fotky', filetypes=[('Fotky','{types}')])))")
        return {"files": json.loads(out) or []}
    except (subprocess.SubprocessError, OSError, ValueError):
        raise HTTPException(500, "Výber fotiek sa neotvoril. Potiahnite fotky priamo do okna aplikácie.")


@app.post("/api/pick-folder")
def pick_folder():
    try:
        return {"folder": _dialog("print(f.askdirectory(title='Vyberte priečinok s fotkami') or '')").strip()}
    except (subprocess.SubprocessError, OSError):
        raise HTTPException(500, "Výber priečinka sa neotvoril. Vložte cestu k fotkám priamo do poľa.")


@app.post("/api/inbox")
async def inbox(request: Request, name: str, modified: int = 0):
    """Fotka potiahnutá do okna. Prehliadač neprezradí jej cestu, preto sa uloží kópia do data/inbox."""
    suffix = Path(name).suffix.lower()
    if suffix not in scanner.EXTS:
        raise HTTPException(400, "Tento typ súboru nie je podporovaný.")
    data = bytearray()
    async for chunk in request.stream():
        data += chunk
        if len(data) > MAX_DROP:
            raise HTTPException(413, "Súbor je príliš veľký.")
    if not data:
        raise HTTPException(400, "Súbor je prázdny.")
    return {"file": str(_save_drop(bytes(data), name, suffix, modified))}


def _save_drop(data: bytes, name: str, suffix: str, modified: int) -> Path:
    folder = cfg.data_dir / "inbox"
    folder.mkdir(exist_ok=True)
    stem = exporter._part(Path(re.split(r"[\\/]", name)[-1]).stem)[:80] or "fotka"
    for i in range(1, 10000):
        path = folder / (f"{stem}{suffix}" if i == 1 else f"{stem}-{i}{suffix}")
        if path.exists() and path.read_bytes() == data:
            return path
        if not path.exists():
            path.write_bytes(data)
            if modified > 0:
                os.utime(path, (modified / 1000, modified / 1000))
            return path
    raise HTTPException(409, "Priečinok s fotkami je plný.")


@app.post("/api/duplicates")
def dups():
    return _start("Hľadanie duplicít", duplicates.find)


@app.post("/api/export")
def export(body: dict = Body(default={})):
    return _start("Export kópií", exporter.export, bool(body.get("only_approved")), bool(body.get("include_dups")),
                  bool(body.get("overwrite")))


@app.post("/api/rename")
def rename(body: dict = Body(default={})):
    """Názvy pôvodných súborov podľa ŠPZ alebo návrat k pôvodným názvom."""
    back = body.get("back", False)
    if type(back) is not bool:
        raise HTTPException(400, "Neplatná voľba.")
    return _start("Vrátenie názvov" if back else "Premenovanie súborov", renamer.run, back)


@app.post("/api/job/cancel")
def cancel():
    jobs.cancel()
    return {"ok": True}


# ---------------- fotky ----------------
def _version(row: dict) -> str:
    """Mení sa s podobou odosielanej kópie, aby prehliadač neukázal starý náhľad."""
    look = [row.get(k) for k in ("src_path", "mtime", "crop", "faces", "keep_faces", "blur", "width", "height", "bbox")]
    return f"{zlib.crc32(repr([look, cfg['photo']]).encode()):x}"


def _waiting(pid: int) -> bool:
    return jobs.waits(pid)


def _present(row: dict, same: int | None = None) -> dict:
    """Riadok s odvodenými údajmi pre rozhranie."""
    row = {k: v for k, v in row.items() if k not in ("plates_json", "car_alt", "landing", "phash", "sha256")}
    found = rules.checks(row, same)
    row.update(checks=found, level=found[0]["level"] if found else "ok", kind=rules.plate_kind(row),
               pretty=plates.pretty(row["plate_country"], row["plate"], plates.split_typed(row.get("plate_text"))),
               final=rules.final_size(row), crop_view=rules.parse_crop(row), v=_version(row), waiting=_waiting(row["id"]),
               **{k: rules._json(row.get(k)) or [] for k in ("tags", "faces", "blur", "dismissed")})
    return row


@app.get("/api/photos")
def photos(view: str = "all", q: str = "", page: int = 0, size: int = 48, sort: str = "id"):
    where, params = db.build_where({"view": view, "q": q})
    order = {"id": "id", "date": "taken_at, id", "plate": "plate, id", "conf": "COALESCE(plate_conf,0), id",
             "new": "id DESC"}.get(sort, "id")
    total = db.q1(f"SELECT COUNT(*) n FROM photos WHERE {where}", params)["n"]
    rows = db.q(f"SELECT * FROM photos WHERE {where} ORDER BY {order} LIMIT ? OFFSET ?",
                [*params, min(max(size, 1), 200), max(page, 0) * size])
    return {"total": total, "rows": [_present(r) for r in rows]}


@app.get("/api/strip")
def strip(view: str = "todo", around: int = 0, size: int = 17):
    """Úsek fotiek okolo vybranej. Bez výberu začne prvou."""
    where, params = db.build_where({"view": view})
    total = db.q1(f"SELECT COUNT(*) n FROM photos WHERE {where}", params)["n"]
    index = db.q1(f"SELECT COUNT(*) n FROM photos WHERE {where} AND id < ?", [*params, around])["n"] if around else 0
    size = min(max(size, 1), 60)
    start = max(0, min(index - size // 2, total - size))
    rows = db.q(f"SELECT * FROM photos WHERE {where} ORDER BY id LIMIT ? OFFSET ?", [*params, size, start])
    return {"total": total, "index": index, "start": start,
            "items": [{"id": r["id"], "review": r["review"], "upload_status": r["upload_status"], "stage": r["stage"],
                       "mtime": r["mtime"], "v": _version(r), "waiting": _waiting(r["id"]),
                       "pretty": plates.pretty(r["plate_country"], r["plate"]),
                       "level": (rules.checks(r) or [{"level": "ok"}])[0]["level"]} for r in rows]}


def _row(pid: int) -> dict:
    r = db.get(pid)
    if not r:
        raise HTTPException(404, "Fotka v knižnici nie je.")
    return r


def _full(row: dict) -> dict:
    """Jedna fotka aj s návrhmi na výber."""
    detail = getattr(jobs.current, "details", {}).get(row["id"], {})
    return _present(row) | {"suggestions": rules._json(row.get("car_alt")) or [], "country_alt": detail.get("country_alt"),
                            "details": site_text(row)}


@app.get("/api/photos/{pid}")
def photo(pid: int):
    row = _row(pid)
    if row["stage"] == "analyzed" and not _waiting(pid):
        try:
            row = rules.ensure(row)
        except Exception:  # noqa: BLE001 - chýbajúci súbor ohlási náhľad aj odoslanie
            pass
    return _full(row)


_TEXT = {"plate", "plate_country", "make", "model", "taken_at", "place", "region", "loc_country", "description", "review",
         "note", "plate_type", "plate_region", "generation"}


def _edits(body: dict, row: dict | None = None) -> dict:
    allowed = _TEXT | {"lat", "lon", "tags", "keep_faces", "dismissed", "crop", "blur"}
    if not isinstance(body, dict) or not body or set(body) - allowed:
        raise HTTPException(400, "Vyberte platné polia fotky.")
    upd = dict(body)
    for key in set(upd) & _TEXT:
        if upd[key] is not None and not isinstance(upd[key], str):
            raise HTTPException(400, f"Neplatná hodnota poľa {key}.")
        if upd[key] is not None and key not in ("description", "note"):
            upd[key] = upd[key].strip()
    if "review" in upd and upd["review"] not in ("skip", "pending"):
        raise HTTPException(400, "Neplatný stav kontroly.")
    for key in ("tags", "dismissed"):
        if key in upd:
            value = upd[key] or []
            if not isinstance(value, list) or len(value) > 40 or not all(isinstance(v, str) and len(v) <= 80 for v in value):
                raise HTTPException(400, f"Neplatná hodnota poľa {key}.")
            upd[key] = json.dumps(list(dict.fromkeys(value)), ensure_ascii=False) if value else None
    if "keep_faces" in upd:
        if type(upd["keep_faces"]) is not bool:
            raise HTTPException(400, "Neplatná voľba rozmazania.")
        upd["keep_faces"] = int(upd["keep_faces"])
    if "crop" in upd:
        upd["crop"] = _crop_value(upd["crop"])
    if "blur" in upd:
        boxes = upd["blur"] or []
        if not isinstance(boxes, list) or len(boxes) > 40 or not all(rules.valid_box(b) for b in boxes):
            raise HTTPException(400, "Neplatné miesto na rozmazanie.")
        upd["blur"] = json.dumps([[round(float(v), 6) for v in b] for b in boxes]) if boxes else None
    if "lat" in upd or "lon" in upd:
        lat, lon = upd.get("lat"), upd.get("lon")
        if not ({"lat", "lon"} <= upd.keys() and ((lat is None and lon is None) or
                (type(lat) in (int, float) and type(lon) in (int, float) and -90 <= lat <= 90 and -180 <= lon <= 180))):
            raise HTTPException(400, "Zadajte obe GPS súradnice v platnom rozsahu.")
        upd["gps_src"] = "manual" if lat is not None else None
    elif "place" in upd and (row is None or row.get("gps_src") != "exif") and upd["place"] != ((row or {}).get("place") or ""):
        # Napísané miesto doplní o súradnice z databázy. Súradnice predošlého miesta už neplatia.
        found = places.exact(upd["place"] or "", cfg.get("home_country") or "") or {}
        upd.update({k: found.get(k) for k in ("region", "loc_country", "lat", "lon")} | {k: upd[k] for k in ("region", "loc_country") if k in upd})
        upd.update(place=found.get("place") or upd["place"], gps_src="manual" if found else None)
    if "plate" in upd:
        typed = plates.split_typed(upd["plate"])
        upd["plate"] = "".join(typed)
        upd["plate_text"] = " ".join(typed) if len(typed) > 1 else None
        if row is None or upd["plate"] != (row.get("plate") or ""):
            upd.update(plate_conf=1.0 if upd["plate"] else 0.0, plate_src="manual" if upd["plate"] else None)
            if row is not None and "plate_type" not in upd:
                upd["plate_type"] = None
        upd["plate_alt"] = None
    if upd.get("plate_type") and upd["plate_type"] not in plates.KINDS:
        raise HTTPException(400, "Vyberte typ značky zo zoznamu.")
    for key in ("plate_country", "loc_country"):
        if key in upd:
            upd[key] = (upd[key] or "").upper() or None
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
        upd.update(car_src="manual", car_alt=None)
    return upd


def _crop_value(value) -> str | None:
    if value is None:
        return None
    if isinstance(value, dict) and value.get("mode") == "off":
        return json.dumps({"mode": "off"})
    names = {f"{a}:{b}" for a, b in rules.RATIOS}
    if not isinstance(value, dict) or not rules.valid_box(value.get("box")) or value.get("ratio") not in names:
        raise HTTPException(400, "Neplatný orez.")
    return json.dumps({"box": [round(float(v), 6) for v in value["box"]], "ratio": value["ratio"], "mode": "manual"})


@app.patch("/api/photos/{pid}")
def patch_photo(pid: int, body: dict = Body(...)):
    _allow_edits(pid)
    r = _row(pid)
    if r["upload_status"] == "uploading":
        raise HTTPException(409, "Práve nahrávanú fotku nemožno upraviť.")
    if r["upload_status"] == "queued" and uploader.batch_active():
        raise HTTPException(409, "Fotka už čaká v aktívnej dávke. Pred úpravou ju zastavte.")
    upd = _edits(body, r)
    if r["upload_status"] in ("queued", "failed", "skipped") and _dequeue(upd):
        upd["upload_status"] = "none"
    db.update(pid, **upd)
    return _full(db.get(pid))


def _same_day(row: dict) -> tuple[str, list]:
    """Fotky z rovnakého dňa, ktorým chýba miesto."""
    if not row["place"] or not row["taken_at"] or row["date_src"] not in ("exif", "manual"):
        return "0=1", []
    return ("""id<>? AND COALESCE(place,'')='' AND lat IS NULL AND review<>'skip' AND date_src IN ('exif','manual')
               AND substr(taken_at,1,10)=? AND upload_status IN ('none','queued','failed','skipped')""",
            [row["id"], row["taken_at"][:10]])


@app.get("/api/photos/{pid}/same-day")
def same_day(pid: int):
    row = _row(pid)
    where, params = _same_day(row)
    return {"count": db.q1(f"SELECT COUNT(*) n FROM photos WHERE {where}", params)["n"], "place": row["place"]}


@app.post("/api/photos/{pid}/same-day")
def spread_place(pid: int):
    """Miesto z jednej fotky použije pre ostatné z toho istého dňa."""
    _allow_queue_changes()
    row = _row(pid)
    where, params = _same_day(row)
    place = {k: row[k] for k in ("place", "region", "loc_country", "lat", "lon")} | {
        "gps_src": "manual" if row["lat"] is not None else None, "updated_at": db.now()}
    return {"updated": db.x(f"UPDATE photos SET {', '.join(f'{k}=?' for k in place)} WHERE {where}", [*place.values(), *params])}


@app.post("/api/photos/{pid}/approve")
def approve(pid: int):
    """Schváli fotku a zaradí ju na nahratie. Porušenie pravidiel webu schváleniu zabráni."""
    _allow_edits(pid)
    _allow_queue_changes()
    r = _row(pid)
    if r["upload_status"] in ("uploading", "done", "check"):
        raise HTTPException(409, "Táto fotka sa už odosielala. Skontrolujte jej stav v časti Nahrávanie.")
    try:
        r = rules.ensure(r)
    except Exception as exc:  # noqa: BLE001
        raise HTTPException(409, "Súbor s fotkou sa nedá otvoriť. Skontrolujte, či ste ho nepresunuli.") from exc
    problems = rules.blocking(r)
    if problems:
        raise HTTPException(409, f"{problems[0]['text']}. {problems[0]['hint']}".strip())
    db.update(pid, review="ok", upload_status="queued", upload_error=None)
    renamer.approved([pid])
    return _full(db.get(pid))


@app.post("/api/photos/{pid}/crop")
def set_crop(pid: int, body: dict = Body(...)):
    """Navrhne orez na zvolený pomer strán alebo priblíži auto. Ručný výrez prijíma PATCH."""
    _allow_edits(pid)
    r = _row(pid)
    if not r["width"] or not r["height"]:
        raise HTTPException(409, "Rozmer fotky nie je známy. Znova ju rozpoznajte.")
    ratio, zoom = body.get("ratio", ""), body.get("zoom", False)
    if ratio not in ("", *(f"{a}:{b}" for a, b in rules.RATIOS)) or type(zoom) is not bool:
        raise HTTPException(400, "Neplatný orez.")
    crop = rules.plan_crop(r["width"], r["height"], rules._json(r["bbox"]), r["plate_rows"] or 1, ratio=ratio, zoom=zoom)
    if crop and (ratio or zoom):
        crop["mode"] = "manual"
    db.update(pid, crop=json.dumps(crop) if crop else None)
    return _full(db.get(pid))


def _allow_edits(pid: int):
    """Počas rozpoznávania sa dajú upravovať fotky, ktoré sú už hotové."""
    if _publishing() or _waiting(pid):
        raise HTTPException(409, "Počkajte, kým sa dokončí rozpoznávanie fotiek." if _publishing()
                            else "Táto fotka čaká na rozpoznanie. Upraviť ju môžete hneď potom.")


# Tieto údaje rozpoznávanie nemení, preto sa dajú hromadne zadať aj fotkám, ktoré naň ešte len čakajú.
_ANYTIME = {"place", "region", "loc_country", "lat", "lon", "gps_src", "description", "note", "taken_at", "date_src", "tags",
            "review", "updated_at"}


def _ready_only(where: str) -> str:
    """Výber bez fotiek, ktoré bežiaca úloha ešte len spracuje."""
    waiting = jobs.waiting()
    return f"({where}) AND id NOT IN ({','.join(map(str, waiting))})" if waiting else f"({where})"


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
    """Hromadná zmena – napr. popis alebo miesto pre všetky fotky z jedného výletu."""
    _allow_queue_changes()
    where, params = _resolve_scope(body)
    s = _edits(body.get("set"))
    if "plate" in s or "crop" in s:
        raise HTTPException(400, "ŠPZ a orez upravte pri konkrétnej fotke.")
    s["updated_at"] = db.now()
    cols = ", ".join(f"{k}=?" for k in s)
    if _dequeue(s):
        cols += ", upload_status=CASE WHEN upload_status='queued' THEN 'none' ELSE upload_status END"
    allowed = f"({where})" if set(s) <= _ANYTIME else _ready_only(where)
    n = db.x(f"UPDATE photos SET {cols} WHERE upload_status<>'uploading' AND {allowed}", [*s.values(), *params])
    return {"updated": n, "waiting": _left_out(where, params) if allowed != f"({where})" else 0}


def _left_out(where: str, params: list) -> int:
    """Koľko fotiek z výberu hromadná zmena vynechala, lebo sa ešte rozpoznávajú."""
    total = db.q1(f"SELECT COUNT(*) n FROM photos WHERE {where}", params)["n"]
    return total - db.q1(f"SELECT COUNT(*) n FROM photos WHERE {_ready_only(where)}", params)["n"]


@app.post("/api/photos/remove")
def remove(body: dict = Body(...)):
    """Odoberie fotky z knižnice. Súbory na disku zostanú. Odoslané fotky sa neodoberajú, aby sa nenahrali znova."""
    _allow_queue_changes()
    where, params = _resolve_scope(body)
    with db.conn() as c:
        gone = c.execute(f"""DELETE FROM photos WHERE upload_status IN ('none','queued','failed','skipped')
                             AND {_ready_only(where)} RETURNING id, src_path""", params).fetchall()
        ids = [r["id"] for r in gone]
        # Databáza môže číslo odobranej fotky prideliť novej, preto na ňu nesmie nič odkazovať.
        c.execute("UPDATE photos SET dup_of=NULL, dup_kind=NULL WHERE dup_of IS NOT NULL AND dup_of NOT IN (SELECT id FROM photos)")
        c.execute("UPDATE upload_log SET photo_id=NULL WHERE photo_id IS NOT NULL AND photo_id NOT IN (SELECT id FROM photos)")
    for pid in ids:
        copies.thumb_path(pid).unlink(missing_ok=True)
    watcher.ignore([r["src_path"] for r in gone])
    return {"removed": len(ids)}


@app.post("/api/photos/approve")
def approve_many(body: dict = Body(...)):
    """Schváli a zaradí viac fotiek naraz. confident vynechá aj fotky, pri ktorých treba niečo overiť."""
    _allow_queue_changes()
    confident = body.get("confident", False)
    if type(confident) is not bool:
        raise HTTPException(400, "Neplatný výber.")
    where, params = _resolve_scope(body)
    rows = db.q(f"""SELECT * FROM photos WHERE review<>'skip' AND upload_status IN ('none','failed','skipped')
                    AND stage='analyzed' AND {_ready_only(where)} ORDER BY id""", params)
    levels = ("bad", "warn") if confident else ("bad",)
    approved, left = [], []
    with db.conn():
        for row in rows:
            problem = ({"text": "Fotku najprv znova rozpoznajte"} if row["faces"] is None else
                       next((c for c in rules.checks(row) if c["level"] in levels), None))
            if problem:
                left.append({"id": row["id"], "text": problem["text"]})
            else:
                db.update(row["id"], commit=False, review="ok", upload_status="queued", upload_error=None)
                approved.append(row["id"])
    renamer.approved(approved)
    return {"updated": len(approved), "left": len(left), "reasons": left[:5]}


@app.get("/api/photos/{pid}/thumb")
def thumb(pid: int):
    path = copies.thumb_path(pid)
    if not path.exists():
        r = db.get(pid)
        if not r:
            raise HTTPException(404)
        try:
            with Image.open(r["src_path"]) as im:
                im.draft("RGB", (640, 640))
                copies.save_thumb(pid, ImageOps.exif_transpose(im).convert("RGB"))
        except Exception:  # noqa: BLE001
            raise HTTPException(404)
    return FileResponse(path, headers={"Cache-Control": "max-age=86400"})


@app.get("/api/photos/{pid}/image")
def image(pid: int, max: int = 1800, edited: bool = False, v: str = ""):  # noqa: A002
    """Fotka na zobrazenie. edited ukáže kópiu tak, ako sa odošle. Náhľad s označením verzie si prehliadač ponechá."""
    r = db.get(pid)
    if not r:
        raise HTTPException(404)
    size = min(4000, 64 if max < 64 else max)
    try:
        if edited:
            im = copies.render(r, max_side=size)
        else:
            with Image.open(r["src_path"]) as source:
                source.draft("RGB", (size, size))
                im = ImageOps.exif_transpose(source).convert("RGB")
                im.thumbnail((size, size))
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=88)
    except Exception:  # noqa: BLE001
        raise HTTPException(404)
    return Response(buf.getvalue(), media_type="image/jpeg",
                    headers={"Cache-Control": "private, max-age=86400" if v else "no-cache"})


@app.get("/api/photos/{pid}/plate")
def plate_crop(pid: int):
    r = db.get(pid)
    if not r or not r.get("bbox"):
        raise HTTPException(404)
    x1, y1, x2, y2 = json.loads(r["bbox"])
    try:
        with Image.open(r["src_path"]) as im:
            im = ImageOps.exif_transpose(im).convert("RGB")
            W, H = im.size
            pw, ph = (x2 - x1) * W, (y2 - y1) * H
            box = (max(0, int(x1 * W - pw * 0.12)), max(0, int(y1 * H - ph * 0.2)),
                   min(W, int(x2 * W + pw * 0.12)), min(H, int(y2 * H + ph * 0.2)))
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
    rule = ("review='ok' AND plate<>'' AND plate_country<>'' AND stage NOT IN ('error','new') "
            "AND (COALESCE(watermark,'')='' OR COALESCE(dismissed,'') LIKE '%\"watermark\"%')")
    if cfg["upload"]["skip_duplicates"]:
        rule += " AND (dup_kind IS NULL OR dup_kind='same_plate' OR (dup_kind='similar' AND COALESCE(dismissed,'') LIKE '%\"duplicate\"%'))"
    return rule


@app.post("/api/upload/enqueue")
def enqueue(body: dict = Body(default={})):
    _allow_queue_changes()
    mode = body.get("mode", "approved")
    if mode == "unqueue":
        return {"updated": db.x("UPDATE photos SET upload_status='none', review='pending' WHERE upload_status='queued'")}
    if mode not in ("failed", "approved"):
        raise HTTPException(400, "Neplatný výber fronty.")
    status = "failed" if mode == "failed" else "none"
    return {"updated": db.x(f"UPDATE photos SET upload_status='queued', upload_error=NULL WHERE upload_status=? AND {_eligible()}",
                            (status,))}


@app.post("/api/upload/resolve")
def resolve(body: dict = Body(...)):
    """Neisté pokusy – používateľ potvrdí, či sa fotka nahrala. Potvrdenie naučí nástroj rozpoznať úspech."""
    _allow_queue_changes()
    pid = body.get("id")
    if type(pid) is not int or type(body.get("done")) is not bool:
        raise HTTPException(400, "Vyberte fotku a výsledok overenia.")
    learned = None
    if body.get("done"):
        row = db.get(pid)
        if not db.x("UPDATE photos SET upload_status='done', uploaded_at=?, upload_error=NULL WHERE id=? AND upload_status='check'", (db.now(), pid)):
            raise HTTPException(409, "Fotka už nečaká na overenie.")
        db.log_upload(pid, "done", "potvrdené ručne")
        learned = learning.learn_success(row)
    else:
        if not db.x(f"UPDATE photos SET upload_status='queued', upload_error=NULL WHERE id=? AND upload_status IN ('failed','check','skipped') AND {_eligible()}", (pid,)):
            raise HTTPException(409, "Skontrolujte schválenie, ŠPZ, krajinu a stav fotky.")
    return {"ok": True, "learned": bool(learned)}


@app.post("/api/upload/{cmd}")
def upload_cmd(cmd: str, body: dict = Body(default={})):
    if cmd not in ("login", "inspect", "test_fill", "start", "resume", "pause", "stop", "skip", "close", "answer"):
        raise HTTPException(400, "Neznámy príkaz.")
    with _work_lock:
        if _publishing() and cmd not in ("pause", "stop", "skip", "answer"):
            raise HTTPException(409, "Prebieha spracovanie priečinka.")
        only = _checked_ids(body["only"]) if "only" in body else None
        if only and cmd != "start":
            raise HTTPException(400, "Výber fotiek platí iba pri spustení.")
        if only and db.q1(f"SELECT COUNT(*) n FROM photos WHERE upload_status='queued' AND id IN ({','.join('?' * len(only))})",
                          only)["n"] != len(set(only)):
            raise HTTPException(409, "Fotka už nečaká na nahratie. Obnovte stránku a skontrolujte jej stav.")
        if cmd in ("start", "resume") and cfg["upload"]["auto_submit"]:
            _consent()
        if not uploader.command(cmd, country=body.get("country"), photo_id=body.get("photo_id"), only=only,
                                done=body.get("done")):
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
    rows = db.q("""SELECT l.ts, l.status, l.message, l.photo_id, p.plate, p.plate_country FROM upload_log l
                   LEFT JOIN photos p ON p.id=l.photo_id ORDER BY l.id DESC LIMIT ?""", (min(max(limit, 1), 1000),))
    return [r | {"pretty": plates.pretty(r["plate_country"], r["plate"])} for r in rows]


# ---------------- nastavenia ----------------
@app.get("/api/config")
def get_config():
    return cfg.data


@app.put("/api/config")
def put_config(body: dict = Body(...)):
    batch = _publishing() or uploader.batch_active()
    if (batch or uploader.busy()) and cfg.differs("upload", body, TEMPO) or batch and any(cfg.differs(k, body) for k in set(body) - {"upload"}):
        raise HTTPException(409, "Tieto nastavenia zmeníte, keď nahrávanie pozastavíte alebo zastavíte.")
    if body.get("data_dir", cfg["data_dir"]) != cfg["data_dir"]:
        raise HTTPException(400, "Priečinok databázy môžete zmeniť v config.json pri vypnutej aplikácii.")
    automatic = body.get("automation")
    folder = automatic.get("watch_folder") if isinstance(automatic, dict) else ""
    if folder and folder != cfg["automation"]["watch_folder"] and not (isinstance(folder, str) and Path(folder).is_dir()):
        raise HTTPException(400, "Vyberte existujúci priečinok.")
    try:
        cfg.save(body)
    except ValueError as exc:
        raise HTTPException(400, str(exc)) from exc
    return cfg.data


@app.get("/api/learned")
def get_learned():
    return learning.overview()


@app.delete("/api/learned")
def forget_learned(body: dict = Body(default={})):
    return {"removed": learning.forget(body.get("kind"), body.get("key"))}


@app.post("/api/lmstudio/check")
def lm_test_url(body: dict = Body(...)):
    return lmstudio.check(body.get("url"))


@app.exception_handler(Exception)
async def _err(_req, exc):
    return JSONResponse({"detail": str(exc) or "Neočakávaná chyba."}, status_code=500)
