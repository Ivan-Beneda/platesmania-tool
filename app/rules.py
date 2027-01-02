"""Pravidlá PlatesMania prevedené na kontroly pred odoslaním.

Vychádza zo znenia https://platesmania.com/rules z 18. 12. 2026. Číslo bodu je pri každej kontrole.
Kontroly iba upozorňujú a pripravujú kópiu. Originál sa nikdy nemení.
"""
from __future__ import annotations

import base64
import json
import statistics
import threading
from functools import lru_cache
from pathlib import Path

import cv2
import numpy as np

from . import countries, plates
from .config import cfg

RATIOS = ((16, 9), (3, 2), (7, 5), (4, 3), (5, 4), (1, 1))  # bod 5.5, na šírku alebo štvorec
MIN_WIDTH, MIN_HEIGHT = 640, 480
MAX_SAME_VEHICLE = 2  # bod 7.1, jedna spredu a jedna zozadu

_MODEL = Path(__file__).resolve().parents[1] / "data" / "models" / "face_detection_yunet_2023mar.onnx"
_face_lock = threading.Lock()

# Nápis, ktorý Bazoš vkladá do pravého dolného rohu. Spoločný začiatok pre .sk aj .cz.
_MARK = ("iVBORw0KGgoAAAANSUhEUgAAAG8AAAAiCAAAAAB0aNgOAAACa0lEQVR42u1W23XcIBC9yUkD08K0gEvAJeASlBK2BaUEpQRUAioBlYBKgBJu"
         "PiQQG6+ddc5Zf3m+AA1z53FnEPAlX/JxcTwkxzDqJ+KRZPbyKJwf53LbAACiIk6eHx/fpa0zOT4I5/uNs/kn4D4RD3OBfiYetofV7TaeYq1L"
         "62PKKU4WAMArMbuKmWLOyZ8lsD7mXK/8my+4tI1Jzbh/A0983aYDP1xdebMfDhEzOCy/drggWJcN6hTOzcDL6ZNBKQAQDMqywhjV8LQBCBZl"
         "XmGcuOnnXf3OCc3TI9CJDL3+QGZ75GKPS8KuYsgkACCJ2dw3X8Z9vkhmrFGTqVfPzO5QyZXLkXTA0Hwc+hq9xkshhBBCyqy+A9IGW2I+tU0m"
         "h1rqqbMRgKE7uY8v1vMqE2KGKZE86XsOIN9YCoDMgJIMTj+AB4yNW2YMuaa54aczhEiesz2Rxzgkcxjv7gcg79lrXI9jangSO6anLuwKbqbD"
         "xezuxQuk7gaYpsFKbziwsehmfABghimS7/Ol/7aXZSCjaRGzfYrSO9bXr+ewTuw59i5eIuWKDKbWbyRTR4ZL/46RHpi874LXu/Aue8rCqR8O"
         "vAvPfgMAJbOc5g3gSXsr2W/j6Xi0V6OpTCQpe59fzwxPRq3c8kcna+81YK2tuN8qnq//E1AFML8A0ChYl03USSmKp9UEwTw3rLIAEhVlWYux"
         "ivK0AfAOZd6KWnMcgMDz8t78zEc3D7X3ohnI4S+tfaJKew7ikWhfbyVbedRS/Op9KGXb1rnsm9/LxSi2dV5QVtwevuXZOqMoawv8RS+qsm1d"
         "Jr7kS/5L/gBvp1V1UsoV3gAAAABJRU5ErkJggg==")


# ---------- pomer strán a orez ----------
def ratio_name(width: int, height: int) -> str | None:
    """Povolený pomer s toleranciou zaokrúhlenia na celý pixel."""
    for a, b in RATIOS:
        if abs(width * b - height * a) < max(a, b):
            return f"{a}:{b}"
    return None


def _largest(width: float, height: float, ratio: tuple[int, int]) -> tuple[int, int]:
    k = int(min(width / ratio[0], height / ratio[1]) + 1e-6)
    return k * ratio[0], k * ratio[1]


def vehicle_box(bbox, width: int, height: int, rows: int = 1) -> tuple[float, float, float, float] | None:
    """Odhad polohy auta podľa skutočného rozmeru tabuľky (520 mm, dvojriadková 340 mm) a auta (1,8 × 1,5 m)."""
    if not bbox:
        return None
    x1, y1, x2, y2 = bbox[0] * width, bbox[1] * height, bbox[2] * width, bbox[3] * height
    w = (x2 - x1) * (5.3 if rows == 2 else 3.5)
    h = w * .85
    cx, cy = (x1 + x2) / 2, (y1 + y2) / 2
    return max(0.0, cx - w / 2), max(0.0, cy - h * .7), min(width, cx + w / 2), min(height, cy + h * .32)


def plan_crop(width: int, height: int, bbox=None, rows: int = 1, frame=None, ratio: str = "",
              zoom: bool = False) -> dict | None:
    """Najmenší potrebný orez na povolený pomer. None znamená, že fotka vyhovuje bez úpravy."""
    if not width or not height:
        return None
    fx1, fy1, fx2, fy2 = frame or (0.0, 0.0, 1.0, 1.0)
    left, top, right, bottom = fx1 * width, fy1 * height, fx2 * width, fy2 * height
    if not frame and not ratio and not zoom and ratio_name(width, height):
        return None
    wanted = [r for r in RATIOS if f"{r[0]}:{r[1]}" == ratio] or list(RATIOS)
    car = vehicle_box(bbox, width, height, rows)
    if zoom and car:
        # Priblíženie ponechá okraj okolo auta a dodrží najmenší povolený rozmer.
        mx, my = (car[2] - car[0]) * .18, (car[3] - car[1]) * .18
        area = [max(left, car[0] - mx), max(top, car[1] - my), min(right, car[2] + mx), min(bottom, car[3] + my)]
        need_w, need_h = area[2] - area[0], area[3] - area[1]
        found = []
        for a, b in wanted:
            k = max(need_w / a, need_h / b, MIN_WIDTH / a, MIN_HEIGHT / b)
            k = min(int(k + 1), int((right - left) / a), int((bottom - top) / b))
            if k:
                # Prednosť má pomer, do ktorého sa auto zmestí celé, až potom menší záber.
                cut = 1 - min(1, a * k / need_w) * min(1, b * k / need_h)
                found.append((round(cut, 2), a * b * k * k, (a * k, b * k, f"{a}:{b}")))
        best = min(found)[2] if found else None
    else:
        sizes = [(*_largest(right - left, bottom - top, r), f"{r[0]}:{r[1]}") for r in wanted]
        best = max(sizes, key=lambda s: s[0] * s[1])
    if not best or not best[0]:
        return None
    w, h, name = best
    cx, cy = ((car[0] + car[2]) / 2, (car[1] + car[3]) / 2) if car else ((left + right) / 2, (top + bottom) / 2)
    x = min(max(left, cx - w / 2), right - w)
    y = min(max(top, cy - h / 2), bottom - h)
    if bbox:
        # Celá tabuľka musí zostať v zábere aj pri nepresnom odhade auta.
        pad = .15 * (bbox[2] - bbox[0]) * width
        x = max(left, min(right - w, min(max(x, bbox[2] * width + pad - w), bbox[0] * width - pad)))
        y = max(top, min(bottom - h, min(max(y, bbox[3] * height + pad - h), bbox[1] * height - pad)))
    box = [round(x / width, 6), round(y / height, 6), round((x + w) / width, 6), round((y + h) / height, 6)]
    return {"box": box, "ratio": name, "mode": "auto"}


def parse_crop(row: dict) -> dict | None:
    """Platný orez fotky. Uložená voľba používateľa má prednosť pred návrhom."""
    stored = _json(row.get("crop"))
    if isinstance(stored, dict) and stored.get("mode") in ("auto", "manual", "off"):
        return stored
    if not cfg["photo"]["auto_crop"]:
        return None
    return plan_crop(row.get("width") or 0, row.get("height") or 0, _json(row.get("bbox")), row.get("plate_rows") or 1)


def crop_pixels(crop: dict | None, width: int, height: int) -> tuple[int, int, int, int] | None:
    """Orez v pixeloch s presným pomerom strán."""
    if not crop or crop.get("mode") == "off" or not valid_box(crop.get("box")):
        return None
    x1, y1, x2, y2 = crop["box"]
    a, _, b = str(crop.get("ratio") or "").partition(":")
    ratio = (int(a), int(b)) if a.isdigit() and b.isdigit() and (int(a), int(b)) in RATIOS else None
    w, h = (x2 - x1) * width, (y2 - y1) * height
    if ratio:
        w, h = _largest(min(width, w + .51), min(height, h + .51), ratio)
    w, h = max(1, round(w)), max(1, round(h))
    x = min(max(0, round((x1 + x2) * width / 2 - w / 2)), width - w)
    y = min(max(0, round((y1 + y2) * height / 2 - h / 2)), height - h)
    return x, y, x + w, y + h


def valid_box(box) -> bool:
    return (isinstance(box, (list, tuple)) and len(box) == 4 and all(type(v) in (int, float) for v in box)
            and 0 <= box[0] < box[2] <= 1 and 0 <= box[1] < box[3] <= 1)


def final_size(row: dict) -> tuple[int, int]:
    width, height = int(row.get("width") or 0), int(row.get("height") or 0)
    box = crop_pixels(parse_crop(row), width, height) if width and height else None
    return (box[2] - box[0], box[3] - box[1]) if box else (width, height)


# ---------- obsah fotky ----------
def content_frame(img: np.ndarray) -> list[float] | None:
    """Vnútro bez jednofarebných čiernych alebo bielych pásov, napr. zo snímky obrazovky."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    h, w = gray.shape

    def empty(line) -> bool:
        mean = float(line.mean())
        return float(line.std()) < 4 and (mean < 14 or mean > 246)

    top = bottom = left = right = 0
    while top < h // 4 and empty(gray[top]):
        top += 1
    while bottom < h // 4 and empty(gray[h - 1 - bottom]):
        bottom += 1
    while left < w // 4 and empty(gray[:, left]):
        left += 1
    while right < w // 4 and empty(gray[:, w - 1 - right]):
        right += 1
    if max(top, bottom, left, right) < 3:
        return None
    # Kompresia rozmaže okraj pásu o niekoľko pixelov.
    pad = [n + 2 if n else 0 for n in (left, top, right, bottom)]
    return [pad[0] / w, pad[1] / h, 1 - pad[2] / w, 1 - pad[3] / h]


def _whiten(gray: np.ndarray) -> np.ndarray:
    gray = gray.astype(np.float32)
    detail = gray - cv2.GaussianBlur(gray, (0, 0), 2.5)
    spread = np.sqrt(cv2.GaussianBlur(detail * detail, (0, 0), 8)) + 2.0
    return np.clip(detail / spread, -2.5, 2.5)


@lru_cache(maxsize=1)
def _mark_template() -> np.ndarray:
    mask = cv2.imdecode(np.frombuffer(base64.b64decode(_MARK), np.uint8), cv2.IMREAD_GRAYSCALE)
    return _whiten(100 + mask.astype(np.float32) * 65 / 255).astype(np.float32)


def watermark(img: np.ndarray) -> str:
    """Názov stránky, ktorej vodoznak je v pravom dolnom rohu. Inak prázdny reťazec."""
    gray = cv2.cvtColor(img, cv2.COLOR_BGR2GRAY) if img.ndim == 3 else img
    template, (h, w) = _mark_template(), gray.shape
    noise = np.random.default_rng(0)  # Rovnomerná plocha nemá vlastnú štruktúru na porovnanie.
    for step in range(33):
        scale = .6 * 1.045 ** step
        rw, rh = int(min(w, 300 * scale)), int(min(h, 110 * scale))
        roi = cv2.resize(gray[h - rh:, w - rw:], (max(1, round(rw / scale)), max(1, round(rh / scale))),
                         interpolation=cv2.INTER_AREA if scale > 1 else cv2.INTER_CUBIC)
        if roi.shape[0] < template.shape[0] + 2 or roi.shape[1] < template.shape[1] + 2:
            continue
        found = cv2.matchTemplate(_whiten(roi) + noise.normal(0, .05, roi.shape).astype(np.float32), template,
                                  cv2.TM_CCOEFF_NORMED)
        _, score, _, (x, y) = cv2.minMaxLoc(found)
        expected = abs(roi.shape[1] - x - 148) <= 7 and abs(roi.shape[0] - y - 47) <= 7
        if score >= (.32 if expected else .42):
            return "Bazoš"
    return ""


@lru_cache(maxsize=1)
def _face_model():
    # Z pamäte, lebo OpenCV na Windows neotvorí cestu s diakritikou.
    return cv2.FaceDetectorYN.create("onnx", np.fromfile(_MODEL, dtype=np.uint8), np.empty(0, np.uint8),
                                     (320, 320), .6, .3, 300)


def _detect_faces(img: np.ndarray) -> list[tuple[float, float, float, float, float]]:
    model = _face_model()
    model.setInputSize((img.shape[1], img.shape[0]))
    _, found = model.detect(img)
    return [] if found is None else [(*map(float, f[:4]), float(f[-1])) for f in found]


def faces(img: np.ndarray) -> list[list[float]]:
    """Rozpoznateľné tváre ako [x1, y1, x2, y2]. Každý nález potvrdí druhý pohľad v inej mierke."""
    if not _MODEL.is_file():
        return []
    h, w = img.shape[:2]
    scale = min(1.0, 2048 / max(h, w))
    small = cv2.resize(img, (round(w * scale), round(h * scale)), interpolation=cv2.INTER_AREA) if scale < 1 else img
    out = []
    with _face_lock:
        for x, y, fw, fh, _ in _detect_faces(small):
            x, y, fw, fh = x / scale, y / scale, fw / scale, fh / scale
            cx, cy, half = x + fw / 2, y + fh / 2, 2.2 * max(fw, fh)
            x0, y0 = int(max(0, cx - half)), int(max(0, cy - half))
            part = img[y0:int(min(h, cy + half)), x0:int(min(w, cx + half))]
            scores = []
            for target in (48, 80, 120):
                f = target / max(fw, fh)
                view = cv2.resize(part, (max(32, round(part.shape[1] * f)), max(32, round(part.shape[0] * f))),
                                  interpolation=cv2.INTER_CUBIC if f > 1 else cv2.INTER_AREA)
                scores.append(max((s for a, b, c, d, s in _detect_faces(view)
                                   if abs((a + c / 2) / f + x0 - cx) < fw * .6 and abs((b + d / 2) / f + y0 - cy) < fh * .6),
                                  default=0.0))
            if statistics.median(scores) >= .7:
                out.append([round(max(0.0, x / w), 5), round(max(0.0, y / h), 5),
                            round(min(1.0, (x + fw) / w), 5), round(min(1.0, (y + fh) / h), 5)])
    return out


def inspect(img: np.ndarray, row: dict, bbox=None, rows: int = 1) -> dict:
    """Údaje o obsahu fotky na uloženie. img je BGR otočený podľa EXIF."""
    fields = {}
    h, w = img.shape[:2]
    width, height = row.get("width") or w, row.get("height") or h
    if (width > height) != (w > h) and w != h:
        width, height = height, width  # Staršia databáza ukladala rozmer pred otočením.
        fields.update(width=width, height=height)
    if not row.get("width") or not row.get("height"):
        fields.update(width=w, height=h)
    fields["faces"] = json.dumps(faces(img))
    fields["watermark"] = watermark(img)
    stored = _json(row.get("crop"))
    if not isinstance(stored, dict) or stored.get("mode") == "auto":
        frame = content_frame(img)
        crop = plan_crop(width, height, bbox, rows, frame) if cfg["photo"]["auto_crop"] else None
        fields["crop"] = json.dumps(crop) if crop else None
    return fields


def ensure(row: dict) -> dict:
    """Doplní kontrolu obsahu fotke zo staršej verzie aplikácie, aby sa bez nej nič neodoslalo."""
    from . import db, recognize
    if row.get("faces") is not None or row["upload_status"] in ("done", "check"):
        return row
    pixels, _ = recognize.load_image(row["src_path"], need_small=False)
    db.update(row["id"], **inspect(pixels, row, _json(row.get("bbox")), row.get("plate_rows") or 1))
    return db.get(row["id"])


# ---------- zoznam kontrol ----------
def _json(value):
    if isinstance(value, str):
        try:
            return json.loads(value)
        except ValueError:
            return None
    return value


def dismissed(row: dict) -> set[str]:
    value = _json(row.get("dismissed"))
    return set(value) if isinstance(value, list) else set()


def related(row: dict) -> int:
    """Počet iných fotiek rovnakej značky, ktoré sú nahrané alebo čakajú na odoslanie."""
    from . import db
    if not row.get("plate"):
        return 0
    return db.q1("""SELECT COUNT(*) n FROM photos WHERE id<>? AND plate=? AND COALESCE(plate_country,'')=?
                    AND upload_status IN ('done','check','queued','uploading')""",
                 (row["id"], row["plate"], row.get("plate_country") or ""))["n"]


def _count(n: int, one: str, few: str, many: str) -> str:
    return f"{n} {one if n == 1 else few if n < 5 else many}"


def checks(row: dict, same: int | None = None) -> list[dict]:
    """Výsledky kontrol od najzávažnejšej. level: bad zastaví odoslanie, warn treba overiť, info a ok iba informujú."""
    out = []
    skip = dismissed(row)

    def add(key, level, text, hint="", fix="", dismiss=""):
        if level in ("bad", "warn") and dismiss and key in skip:
            level, hint = "ok", "Potvrdené vami."
        out.append({"id": key, "level": level, "text": text, "hint": hint, "fix": fix, "dismiss": dismiss})

    if row.get("dup_kind") in ("exact", "similar"):
        exact = row["dup_kind"] == "exact"
        add("duplicate", "bad" if cfg["upload"]["skip_duplicates"] else "warn",
            f"Presná kópia fotky #{row.get('dup_of')}" if exact else f"Veľmi sa podobá na fotku #{row.get('dup_of')}",
            "Rovnakú fotku web druhýkrát neprijíma (bod 7.6).", dismiss="" if exact else "Je to iný záber")
    if row.get("watermark"):
        add("watermark", "bad", f"Vodoznak {row['watermark']}",
            "Web prijíma iba vlastné fotky bez cudzích vodoznakov (body 4.3 a 16.17).", dismiss="Vodoznak tam nie je")

    plate, country = row.get("plate") or "", row.get("plate_country") or ""
    limits = cfg["recognition"]
    if not plate or not country:
        add("plate", "bad", "Doplňte ŠPZ a krajinu", "Bez nich sa formulár nedá vyplniť.", fix="plate")
    else:
        if row.get("plate_alt"):
            add("plate", "warn", "Overte čítanie ŠPZ", f"Ďalšia možnosť je {row['plate_alt']}.", fix="plate")
        elif (row.get("plate_conf") or 0) < limits["min_plate_conf"]:
            add("plate", "warn", "Overte čítanie ŠPZ", "Čítanie je neisté.", fix="plate")
        if (row.get("country_conf") or 0) < limits["min_country_conf"]:
            add("country", "warn", "Overte krajinu ŠPZ", fix="plate_country")
        elif country in countries.NO_GALLERY:
            add("country", "warn", f"{countries.name_sk(country)} nemusí mať galériu", "K 1. 1. 2027 ju web neponúkal.")
        kind = plate_kind(row)
        if kind != "standard":
            add("type", "info", f"Typ značky · {plates.KINDS.get(kind, kind).lower()}",
                "Typ overte aj vo formulári.", fix="plate_type")

    width, height = final_size(row)
    if width and height:
        crop = crop_pixels(parse_crop(row), row["width"], row["height"])
        name = ratio_name(width, height)
        if not name:
            add("ratio", "bad", "Nepovolený pomer strán", "Web prijíma 1:1, 5:4, 4:3, 7:5, 3:2 a 16:9 na šírku (bod 5.5).",
                fix="crop")
        elif width < MIN_WIDTH or height < MIN_HEIGHT:
            add("ratio", "bad", f"Malé rozlíšenie {width} × {height}", "Web vyžaduje aspoň 640 × 480 (bod 5.5).")
        elif crop:
            add("ratio", "info", f"Orezanie na {name} · {width} × {height}", "Originál zostane bez zmeny.", fix="crop")
        else:
            add("ratio", "ok", f"Pomer strán {name}")
        bbox = _json(row.get("bbox"))
        if valid_box(bbox):
            car = vehicle_box(bbox, row["width"], row["height"], row.get("plate_rows") or 1)
            share = (car[2] - car[0]) * (car[3] - car[1]) / max(1, width * height)
            if share < .09:
                add("vehicle", "warn", "Auto je na fotke malé", "Má zaberať aspoň devätinu záberu (bod 6.5).", fix="zoom",
                    dismiss="Auto je dosť veľké")

    found = _json(row.get("faces")) or []
    if found:
        text = _count(len(found), "tvár", "tváre", "tvárí")
        if row.get("keep_faces"):
            add("faces", "warn", f"{text} bez rozmazania", "Rozpoznateľné tváre musia byť rozmazané (bod 4.7).", fix="faces",
                dismiss="Tvár sa nedá rozpoznať")
        elif cfg["photo"]["blur_faces"]:
            add("faces", "info", f"Rozmaže sa {text}", "Platí iba pre odosielanú kópiu.", fix="faces")
        else:
            add("faces", "warn", f"{text} bez rozmazania", "Rozmazávanie je vypnuté v Nastaveniach (bod 4.7).",
                dismiss="Tvár sa nedá rozpoznať")

    if not row.get("make"):
        add("car", "warn", "Doplňte výrobcu a model", "Ak si nie ste istí, ponechajte ich prázdne (bod 12.3).", fix="make")
    elif not row.get("model"):
        add("car", "warn", "Doplňte model", "Ak si nie ste istí, ponechajte ho prázdny (bod 12.3).", fix="model")
    if not row.get("place"):
        add("place", "warn", "Doplňte miesto fotenia", "Web vyžaduje aspoň región a krajinu (bod 14.1).", fix="place",
            dismiss="Miesto nepoznám")
    elif not row.get("loc_country") and "," not in row["place"]:
        add("place", "warn", "Miesto bez krajiny", "Vyberte ho zo zoznamu alebo napíšte aj krajinu (bod 14.1).", fix="place",
            dismiss="Takto to stačí")

    same = related(row) if same is None else same
    if same >= MAX_SAME_VEHICLE:
        add("same", "bad", f"Rovnaké auto už máte {same}×", "Povolené sú dve fotky, spredu a zozadu (bod 7.1).",
            dismiss="Ide o výnimku podľa bodu 7.2")
    elif same:
        add("same", "warn", "Druhá fotka rovnakého auta", "Musí ukazovať opačnú stranu než prvá (bod 7.1).",
            dismiss="Je z opačnej strany")
    if not row.get("camera") and row.get("date_src") != "exif" and not row.get("watermark"):
        add("origin", "warn", "Chýbajú údaje z fotoaparátu", "Snímky obrazovky a stiahnuté obrázky web neprijíma (bod 16.17).",
            dismiss="Je to moja vlastná fotka")
    order = {"bad": 0, "warn": 1, "info": 2, "ok": 3}
    return sorted(out, key=lambda c: order[c["level"]])


def blocking(row: dict, same: int | None = None) -> list[dict]:
    return [c for c in checks(row, same) if c["level"] == "bad"]


def plate_kind(row: dict) -> str:
    """Typ značky. Voľba používateľa má prednosť pred odhadom podľa tvaru."""
    chosen = row.get("plate_type") or ""
    if chosen in plates.KINDS:
        return chosen
    result = plates.read(row.get("plate_country"), row.get("plate") or "")
    return result.kind if result.score and not result.changed else "standard"
