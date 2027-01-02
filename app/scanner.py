"""Načítanie priečinka fotiek: hash, perceptuálny hash, EXIF dátum a GPS, offline geokódovanie."""
from __future__ import annotations

import hashlib
import os
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime
from pathlib import Path

import imagehash
from PIL import Image, ImageOps

from . import db
from .config import cfg

try:
    import pillow_heif

    pillow_heif.register_heif_opener()
except Exception:  # noqa: BLE001
    pass

Image.MAX_IMAGE_PIXELS = 300_000_000
EXTS = {".jpg", ".jpeg", ".png", ".heic", ".heif", ".webp", ".tif", ".tiff"}


def _ratio(v) -> float:
    try:
        return float(v)
    except Exception:  # noqa: BLE001
        n, d = v
        return float(n) / float(d) if d else 0.0


def _dms(v) -> float:
    d, m, s = (list(v) + [0, 0, 0])[:3]
    return _ratio(d) + _ratio(m) / 60 + _ratio(s) / 3600


def parse_exif(exif) -> tuple[str | None, float | None, float | None]:
    taken = None
    try:
        sub = exif.get_ifd(0x8769)
    except Exception:  # noqa: BLE001
        sub = {}
    for raw in (sub.get(36867), sub.get(36868), exif.get(306)):
        if raw:
            s = str(raw).strip().replace("\x00", "")
            for fmt in ("%Y:%m:%d %H:%M:%S", "%Y-%m-%d %H:%M:%S", "%Y:%m:%d %H:%M"):
                try:
                    taken = datetime.strptime(s[:19], fmt).isoformat(timespec="seconds")
                    break
                except ValueError:
                    continue
            if taken:
                break
    lat = lon = None
    try:
        gps = exif.get_ifd(0x8825)
        if gps and 2 in gps and 4 in gps:
            lat = _dms(gps[2])
            lon = _dms(gps[4])
            if str(gps.get(1, "N")).upper().startswith("S"):
                lat = -lat
            if str(gps.get(3, "E")).upper().startswith("W"):
                lon = -lon
            if (abs(lat) < 1e-6 and abs(lon) < 1e-6) or abs(lat) > 90 or abs(lon) > 180:
                lat = lon = None
    except Exception:  # noqa: BLE001
        lat = lon = None
    return taken, lat, lon


def read_meta(path: str) -> dict:
    st = os.stat(path)
    h = hashlib.sha256()
    with open(path, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    with Image.open(path) as im:
        w, hgt = im.size
        exif = im.getexif()
        if exif.get(0x0112) in (5, 6, 7, 8):
            w, hgt = hgt, w  # Rozmer po otočení podľa EXIF, rovnako ako ho uvidí používateľ.
        taken, lat, lon = parse_exif(exif)
        maker, model = (str(exif.get(tag) or "").replace("\x00", "").replace("|", " ").strip()[:60]
                        for tag in (0x010F, 0x0110))
        try:
            im.draft("RGB", (512, 512))
        except Exception:  # noqa: BLE001
            pass
        im2 = ImageOps.exif_transpose(im)
        ph = str(imagehash.phash(im2.convert("L")))
    date_src = "exif"
    if not taken:
        taken = datetime.fromtimestamp(st.st_mtime).isoformat(timespec="seconds")
        date_src = "file"
    return {
        "file_size": st.st_size, "mtime": st.st_mtime, "sha256": h.hexdigest(), "phash": ph,
        "width": w, "height": hgt, "taken_at": taken, "date_src": date_src, "lat": lat, "lon": lon,
        "gps_src": "exif" if lat is not None else None, "camera": f"{maker}|{model}" if maker or model else None,
    }


def internal() -> set[Path]:
    """Priečinky, do ktorých si aplikácia ukladá vlastné súbory. Ich obrázky nie sú fotky používateľa."""
    return {(cfg.data_dir / name).resolve() for name in
            ("thumbs", "upload_tmp", "models", "browser-profile", "export", "inbox")}


def list_images(folder: str, recursive: bool = True) -> list[str]:
    root = Path(folder).resolve()
    if not root.is_dir():
        raise ValueError(f"Priečinok neexistuje: {folder}")
    out, own = [], internal()
    if any(root.is_relative_to(d) for d in own):
        return []
    if recursive:
        for dp, dirs, fn in os.walk(root):
            dirs[:] = [d for d in dirs if Path(dp) / d not in own]
            for n in fn:
                if Path(n).suffix.lower() in EXTS:
                    out.append(str(Path(dp) / n))
    else:
        out = [str(p) for p in root.iterdir() if p.suffix.lower() in EXTS and p.is_file()]
    out.sort()
    return out


def scan(job, folder: str, recursive: bool = True, *, files: list[str] | None = None) -> list[int]:
    job.message = "Hľadám fotky…"
    paths = list_images(folder, recursive) if files is None else [str(Path(p).resolve()) for p in files]
    c = db.conn()
    # Windows nerozlišuje veľkosť písmen v ceste, SQLite áno.
    known = db.q("SELECT src_path, out_path FROM photos")
    originals = {Path(r["src_path"]).absolute() for r in known}
    copies = {Path(r["out_path"]).absolute() for r in known if r["out_path"]}
    selected = {Path(p) for p in paths} - copies
    with c:
        c.executemany("INSERT OR IGNORE INTO photos(src_path, stage, updated_at) VALUES(?, 'new', ?)",
                      [(p, db.now()) for p in paths if Path(p) in selected and Path(p) not in originals])
    matches = [r for r in db.q("SELECT id, src_path, stage, sha256 FROM photos ORDER BY id")
               if Path(r["src_path"]).absolute() in selected]
    todo = [r for r in matches if r["stage"] == "new" or (r["stage"] == "error" and not r["sha256"])]
    job.total = len(todo)
    job.message = f"Nájdených {len(paths)} fotiek, spracúvam {len(todo)} nových…"

    def work(row):
        try:
            return row["id"], read_meta(row["src_path"]), None
        except Exception as e:  # noqa: BLE001
            return row["id"], None, str(e)

    workers = max(2, min(8, (os.cpu_count() or 4)))
    failed = 0
    moved: dict[int, int] = {}
    batch = workers * 2
    with ThreadPoolExecutor(max_workers=workers) as ex:
        # Pri zrušení dokonči len malú dávku, nie celé tisíce čakajúcich fotiek.
        for start in range(0, len(todo), batch):
            job.check()
            results = list(ex.map(work, todo[start:start + batch]))
            with c:
                for pid, meta, err in results:
                    if meta and (old := _moved(pid, meta["sha256"])):
                        moved[pid] = old
                    elif meta:
                        db.update(pid, commit=False, stage="scanned", error=None, **meta)
                    else:
                        failed += 1
                        db.update(pid, commit=False, stage="error", error=f"Nedá sa načítať: {err}")
            job.step(len(results), f"Spracované {job.done + len(results)}/{job.total}")
    geocode_missing(job)
    job.message = f"Hotovo – {len(paths)} fotiek v priečinku, načítané: {len(todo) - failed}, chyby: {failed}."
    return list(dict.fromkeys(moved.get(r["id"], r["id"]) for r in matches))


def _moved(pid: int, sha256: str) -> int | None:
    """Presunutý súbor priradí k pôvodnej fotke, aby sa nestratili údaje ani stav nahratia."""
    new = db.get(pid)
    for old in db.q("SELECT id, src_path FROM photos WHERE sha256=? AND id<>? ORDER BY id", (sha256, pid)):
        if not Path(old["src_path"]).exists():
            c = db.conn()
            c.execute("DELETE FROM photos WHERE id=?", (pid,))
            c.execute("UPDATE photos SET src_path=?, mtime=?, updated_at=? WHERE id=?",
                      (new["src_path"], os.stat(new["src_path"]).st_mtime, db.now(), old["id"]))
            return old["id"]
    return None


def geocode_missing(job=None) -> int:
    rows = db.q("SELECT id, lat, lon, region, loc_country FROM photos WHERE lat BETWEEN -90 AND 90 "
                "AND lon BETWEEN -180 AND 180 AND (place IS NULL OR place='')")
    if not rows:
        return 0
    if job:
        job.message = f"Zisťujem miesto podľa GPS pre {len(rows)} fotiek (offline)…"
    import reverse_geocode

    res = reverse_geocode.search([(r["lat"], r["lon"]) for r in rows])
    with db.conn():
        for r, g in zip(rows, res):
            db.update(r["id"], commit=False, place=g.get("city") or "", region=r["region"] or g.get("state") or "",
                      loc_country=r["loc_country"] or (g.get("country_code") or "").upper())
    return len(rows)
