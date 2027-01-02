"""Príprava odosielanej alebo exportovanej kópie. Originál sa iba číta.

Kópia sa upraví len vtedy, keď to treba: orez na povolený pomer, rozmazanie tvárí, veľkosť, formát
alebo miesto a dátum, ktoré používateľ doplnil ručne. Inak sa použijú pôvodné bajty.
"""
from __future__ import annotations

import io
import os
from datetime import datetime
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageOps

from . import rules
from . import scanner  # noqa: F401  (HEIC)
from .config import cfg


def limits() -> tuple[int, int, int]:
    return int(float(cfg["max_upload_mb"]) * 1024 * 1024), int(cfg["jpeg_quality"]), int(cfg.get("max_side_px") or 0)


def needs_convert(path: str) -> bool:
    """Formát alebo veľkosť súboru nevyhovuje bez ohľadu na úpravy fotky."""
    max_bytes, _, max_side = limits()
    if Path(path).suffix.lower() not in (".jpg", ".jpeg") or os.path.getsize(path) > max_bytes:
        return True
    if max_side:
        with Image.open(path) as im:
            return max(im.size) > max_side
    return False


def _blurred(row: dict) -> list[tuple[list[float], bool]]:
    """Plochy na rozmazanie ako (obdĺžnik, tvár). Tvár sa rozmaže aj s okolím, ručne označené miesto presne."""
    found = [] if row.get("keep_faces") or not cfg["photo"]["blur_faces"] else rules._json(row.get("faces"))
    boxes = [(b, True) for b in found or []] + [(b, False) for b in rules._json(row.get("blur")) or []]
    return [(b, face) for b, face in boxes if rules.valid_box(b)]


def _own_details(row: dict) -> bool:
    """Miesto alebo dátum doplnil používateľ, v súbore teda chýbajú."""
    return cfg["photo"]["embed_details"] and (row.get("date_src") == "manual" or row.get("gps_src") == "manual")


def needs_edit(row: dict) -> bool:
    crop = rules.parse_crop(row)
    return bool((crop and crop.get("mode") != "off") or _blurred(row) or _own_details(row))


def render(row: dict, source=None, max_side: int = 0) -> Image.Image:
    """Obrázok tak, ako sa odošle. Používa ho aj náhľad v Pracovni."""
    with Image.open(source or row["src_path"]) as im:
        if max_side:
            im.draft("RGB", (max_side * 2, max_side * 2))
        im = ImageOps.exif_transpose(im)
        im = im if im.mode == "RGB" else im.convert("RGB")
        im.load()
    for (x1, y1, x2, y2), face in _blurred(row):
        w, h = (x2 - x1) * im.width * (.32 if face else 0), (y2 - y1) * im.height * (.32 if face else 0)
        box = (max(0, int(x1 * im.width - w)), max(0, int(y1 * im.height - h)),
               min(im.width, int(x2 * im.width + w) + 1), min(im.height, int(y2 * im.height + h) + 1))
        part = im.crop(box)
        # Zmenšenie na niekoľko bodov odstráni podobu nenávratne, samotné rozostrenie by nestačilo.
        flat = part.resize((5, 6), Image.Resampling.BOX).resize(part.size, Image.Resampling.BICUBIC)
        mask = None
        if face:
            mask, edge = Image.new("L", part.size, 0), max(1, round(part.width * .09))
            ImageDraw.Draw(mask).ellipse((edge, edge, part.width - 1 - edge, part.height - 1 - edge), fill=255)
            mask = mask.filter(ImageFilter.GaussianBlur(edge * .45))
        im.paste(flat, box[:2], mask)
    box = rules.crop_pixels(rules.parse_crop(row), im.width, im.height)
    if box:
        im = im.crop(box)
    if max_side:
        im.thumbnail((max_side, max_side), Image.Resampling.LANCZOS)
    return im


def thumb_path(pid: int) -> Path:
    return cfg.data_dir / "thumbs" / f"{pid}.jpg"


def save_thumb(pid: int, im: Image.Image) -> Path:
    """Malý náhľad do poradia a knižnice. Pri rozpoznávaní vznikne hneď, lebo fotka je už načítaná."""
    path = thumb_path(pid)
    path.parent.mkdir(exist_ok=True)
    im = im.copy()
    im.thumbnail((420, 420))
    im.save(path, "JPEG", quality=80)
    return path


def _shrink(im: Image.Image, factor: float) -> Image.Image:
    """Zmenšenie, ktoré zachová presný pomer strán."""
    w, h = max(1, int(im.width * factor)), max(1, int(im.height * factor))
    name = rules.ratio_name(im.width, im.height)
    if name:
        a, b = map(int, name.split(":"))
        k = max(1, min(w // a, h // b))
        w, h = k * a, k * b
    return im.resize((w, h), Image.Resampling.LANCZOS)


def encode(im: Image.Image, max_bytes: int, quality: int, max_side: int = 0) -> bytes:
    if max_side and max(im.size) > max_side:
        im = _shrink(im, max_side / max(im.size))
    while True:
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=quality, optimize=True)
        if buf.tell() <= max_bytes:
            return buf.getvalue()
        if quality > 78:
            quality -= 6
        elif max(im.size) < 800:
            raise ValueError("Fotka sa nezmestí do nastaveného limitu veľkosti.")
        else:
            im = _shrink(im, .85)


def _dms(value: float):
    value = abs(value)
    degrees = int(value)
    minutes = int((value - degrees) * 60)
    return (degrees, 1), (minutes, 1), (round((value - degrees - minutes / 60) * 3600 * 100), 100)


def _details(row: dict, base: dict | None = None) -> bytes:
    """EXIF iba s dátumom, polohou a typom fotoaparátu. Pôvodná miniatúra by mohla ukázať nerozmazanú tvár."""
    import piexif

    exif = base or {"0th": {}, "Exif": {}, "GPS": {}}
    exif["thumbnail"], exif["1st"] = None, {}
    if row.get("taken_at") and row.get("date_src") in ("exif", "manual"):
        stamp = datetime.fromisoformat(row["taken_at"]).strftime("%Y:%m:%d %H:%M:%S").encode()
        exif["0th"][piexif.ImageIFD.DateTime] = stamp
        exif["Exif"][piexif.ExifIFD.DateTimeOriginal] = stamp
    if row.get("lat") is not None and row.get("lon") is not None:
        exif["GPS"] = {
            piexif.GPSIFD.GPSVersionID: (2, 3, 0, 0),
            piexif.GPSIFD.GPSLatitudeRef: b"N" if row["lat"] >= 0 else b"S", piexif.GPSIFD.GPSLatitude: _dms(row["lat"]),
            piexif.GPSIFD.GPSLongitudeRef: b"E" if row["lon"] >= 0 else b"W", piexif.GPSIFD.GPSLongitude: _dms(row["lon"]),
        }
    if base is None:
        exif["0th"][piexif.ImageIFD.Orientation] = 1
        maker, _, model = (row.get("camera") or "").partition("|")
        if maker:
            exif["0th"][piexif.ImageIFD.Make] = maker.encode("ascii", "ignore")
        if model:
            exif["0th"][piexif.ImageIFD.Model] = model.encode("ascii", "ignore")
    return piexif.dump(exif)


def prepare(row: dict, data: bytes | None = None, reserve: int = 0) -> bytes:
    """Bajty hotovej kópie. Ak netreba nič meniť, vráti presne pôvodný súbor. reserve je miesto pre ďalší popis."""
    import piexif

    src = row["src_path"]
    data = Path(src).read_bytes() if data is None else data
    max_bytes, quality, max_side = limits()
    max_bytes -= reserve
    crop = rules.parse_crop(row)
    redraw = (Path(src).suffix.lower() not in (".jpg", ".jpeg") or len(data) > max_bytes
              or bool(crop and crop.get("mode") != "off") or bool(_blurred(row)))
    if not redraw and max_side:
        with Image.open(io.BytesIO(data)) as im:
            redraw = max(im.size) > max_side
    if redraw:
        # Rezerva na údaje, ktoré sa doplnia až po kompresii.
        data = encode(render(row, io.BytesIO(data)), max_bytes - min(4096, max_bytes // 20), quality, max_side)
        base = None
    elif _own_details(row):
        try:
            base = piexif.load(data)
        except Exception:  # noqa: BLE001 - poškodený EXIF nahradí nový
            base = {"0th": {}, "Exif": {}, "GPS": {}}
    else:
        return data
    out = io.BytesIO()
    piexif.insert(_details(row, base), data, out)
    return out.getvalue()
