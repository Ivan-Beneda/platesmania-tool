"""Export: premenované KÓPIE fotiek (originály sa nikdy nemenia), popisy, CSV."""
from __future__ import annotations

import csv
import io
import os
import re
import shutil
import tempfile
import unicodedata
from itertools import count
from pathlib import Path

from PIL import Image, ImageOps

from . import countries, db
from . import scanner  # noqa: F401  (HEIC)
from .config import cfg
from .values import photo_values, render

_BAD = re.compile(r'[<>:"/\\|?*\x00-\x1f]')


def _part(v) -> str:
    s = _BAD.sub("", str(v or "")).strip(" .")
    s = re.sub(r"\s+", "-", s)[:180].rstrip(".")
    reserved = os.path.isreserved(s) if hasattr(os.path, "isreserved") else Path(s).is_reserved()
    return "_" + s if reserved else s


def build_name(row: dict) -> str:
    v = photo_values(row)
    v = {k: _part(val) for k, val in v.items()}
    if not v["plate"]:
        v["plate"] = "bez-SPZ"
    name = cfg["filename_pattern"].format_map(type("S", (dict,), {"__missing__": lambda s, k: ""})(v))
    name = re.sub(r"[_\-]{2,}", lambda m: m.group(0)[0], name).strip("_-. ")
    return _part(name) or f"foto_{row['id']}"


def ascii_fold(s: str) -> str:
    return unicodedata.normalize("NFKD", s).encode("ascii", "ignore").decode()


def set_description(path: str, desc: str) -> bool:
    """Zapíše popis do EXIF kópie (ImageDescription + XPComment pre Windows) bez prekomprimovania."""
    try:
        import piexif

        try:
            d = piexif.load(path)
        except Exception:  # noqa: BLE001
            d = {"0th": {}, "Exif": {}, "GPS": {}, "1st": {}, "thumbnail": None}
        d["0th"][piexif.ImageIFD.ImageDescription] = ascii_fold(desc).encode("ascii", "ignore")
        d["0th"][piexif.ImageIFD.XPComment] = tuple((desc + "\x00").encode("utf-16le"))
        d["0th"][piexif.ImageIFD.XPTitle] = tuple((desc + "\x00").encode("utf-16le"))
        if d.get("thumbnail") and len(d["thumbnail"]) > 60000:
            d["thumbnail"] = None
        piexif.insert(piexif.dump(d), path)
        return True
    except Exception:  # noqa: BLE001
        return False


def save_jpeg(src: str, dst: str, max_bytes: int, quality: int = 92, max_side: int = 0) -> None:
    if Path(dst).exists() and os.path.samefile(src, dst):
        raise ValueError("Cieľ je zhodný s originálom.")
    with Image.open(src) as im:
        exif = im.getexif()
        im = ImageOps.exif_transpose(im)
        if im.mode != "RGB":
            im = im.convert("RGB")
        if max_side and max(im.size) > max_side:
            im.thumbnail((max_side, max_side), Image.LANCZOS)
        if 0x0112 in exif:
            exif[0x0112] = 1
        try:
            exif_bytes = exif.tobytes()
        except Exception:  # noqa: BLE001
            exif_bytes = b""
        q = quality
        while True:
            buf = io.BytesIO()
            im.save(buf, "JPEG", quality=q, optimize=True, exif=exif_bytes)
            if buf.tell() <= max_bytes:
                break
            if q > 78:
                q -= 6
            else:
                w, h = im.size
                if max(w, h) < 800:
                    raise ValueError("Fotka sa nezmestí do nastaveného limitu veľkosti.")
                im = im.resize((max(1, int(w * 0.85)), max(1, int(h * 0.85))), Image.LANCZOS)
    Path(dst).write_bytes(buf.getvalue())


def needs_convert(path: str) -> bool:
    ext = Path(path).suffix.lower()
    max_bytes = int(float(cfg["max_upload_mb"]) * 1024 * 1024)
    if ext not in (".jpg", ".jpeg") or os.path.getsize(path) > max_bytes:
        return True
    max_side = int(cfg.get("max_side_px") or 0)
    if max_side:
        with Image.open(path) as im:
            return max(im.size) > max_side
    return False


def make_copy(row: dict, dst: Path, desc: str | None = None) -> bool:
    src = row["src_path"]
    if dst.exists() and os.path.samefile(src, dst):
        raise ValueError("Cieľ je zhodný s originálom.")
    if desc is None:
        desc = photo_values(row)["description"]
    max_bytes = int(float(cfg["max_upload_mb"]) * 1024 * 1024)
    quality, max_side = int(cfg["jpeg_quality"]), int(cfg.get("max_side_px") or 0)
    # Pracuj v cieľovom priečinku na dočasnej kópii. Ani pri chybe
    # prepočtu alebo zápisu EXIF neprepíš už hotovú fotku.
    with tempfile.TemporaryDirectory(dir=dst.parent) as tmp:
        image = Path(tmp) / "foto.jpg"
        if needs_convert(src):
            save_jpeg(src, str(image), max_bytes, quality, max_side)
        else:
            shutil.copyfile(src, image)
        size = image.stat().st_size
        written = set_description(str(image), desc)
        if image.stat().st_size > max_bytes:
            reserve = image.stat().st_size - size + 512
            save_jpeg(src, str(image), max_bytes - reserve, quality, max_side)
            written = set_description(str(image), desc)
            if image.stat().st_size > max_bytes:
                raise ValueError("Fotka s popisom presahuje nastavený limit veľkosti.")
        note = image.with_suffix(".txt")
        note.write_text(desc + "\n", encoding="utf-8")
        image.replace(dst)
        note.replace(dst.with_suffix(".txt"))
        return written


def _destination(row: dict, root: Path, values: dict, originals: set[Path]) -> Path:
    sub = _part(render(cfg.get("subfolder_pattern") or "", values))
    folder = (root / sub).resolve()
    if not folder.is_relative_to(root):
        raise ValueError("Podpriečinok smeruje mimo cieľa exportu.")
    folder.mkdir(parents=True, exist_ok=True)
    base = build_name(row)
    previous = Path(row["out_path"]) if row.get("out_path") else None
    for i in count(1):
        dst = folder / (f"{base}.jpg" if i == 1 else f"{base}-{i}.jpg")
        note = dst.with_suffix(".txt")
        if dst in originals or dst.is_symlink() or note.is_symlink():
            continue
        if dst == previous or (not dst.exists() and not note.exists()):
            return dst


def export(job, only_approved: bool = False, include_dups: bool = False, overwrite: bool = False) -> None:
    where = ["stage='analyzed'", "review<>'skip'"]
    if only_approved:
        where.append("review='ok'")
    if not include_dups:
        where.append("(dup_kind IS NULL OR dup_kind='same_plate')")
    rows = db.q(f"SELECT * FROM photos WHERE {' AND '.join(where)} ORDER BY taken_at, id")
    out_root = cfg.output_dir.resolve()
    job.total = len(rows)
    originals = {Path(r["src_path"]).absolute() for r in db.q("SELECT src_path FROM photos")}
    n = failed = no_exif = 0
    first_error = ""
    csv_rows = []
    for row in rows:
        job.check()
        try:
            v = photo_values(row)
            dst = _destination(row, out_root, v, originals)
            desc = v["description"]
            if overwrite or not dst.is_file():
                if not make_copy(row, dst, desc):
                    no_exif += 1
                db.update(row["id"], out_path=str(dst), error=None)
                n += 1
            csv_rows.append((dict(row, description=desc), dst))
        except Exception as e:  # noqa: BLE001
            failed += 1
            first_error = first_error or f"#{row['id']}: {e}"
            db.update(row["id"], error=f"Export zlyhal: {e}")
        job.step(1, f"Spracované {job.done + 1}/{job.total}")
    if not csv_rows:
        if failed:
            raise RuntimeError(f"Export zlyhal pri {failed} fotkách. {first_error}")
        job.message = "Žiadne fotky na export. Skontrolujte schválenie a duplicity."
        return
    with tempfile.TemporaryDirectory(dir=out_root) as tmp:
        report = Path(tmp) / "export.csv"
        _write_csv(report, csv_rows)
        report.replace(out_root / "export.csv")
    job.message = f"Hotovo: {n} nových kópií v {out_root} (spolu {len(csv_rows)} v export.csv)."
    if no_exif:
        job.message += f" Popis iba v TXT a CSV pri {no_exif} fotkách."
    if failed:
        job.message += f" Chyby: {failed}. {first_error}"


def _write_csv(report: Path, csv_rows: list) -> None:
    with report.open("w", newline="", encoding="utf-8-sig") as f:
        w = csv.writer(f, delimiter=";")
        w.writerow(["id", "subor", "original", "spz", "krajina", "krajina_nazov", "vyrobca", "model", "datum",
                    "miesto", "region", "lat", "lon", "popis", "duplicita", "duplicita_k"])
        for row, dst in csv_rows:
            w.writerow([row["id"], str(dst), row["src_path"], row.get("plate") or "", row.get("plate_country") or "",
                        countries.name_sk(row.get("plate_country")), row.get("make") or "", row.get("model") or "",
                        row.get("taken_at") or "", row.get("place") or "", row.get("region") or "",
                        row.get("lat"), row.get("lon"), row.get("description") or "",
                        row.get("dup_kind") or "", row.get("dup_of") or ""])
