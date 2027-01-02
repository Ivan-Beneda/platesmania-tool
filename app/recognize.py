"""Rozpoznávanie ŠPZ a krajiny (fast-alpr, offline ONNX) + voliteľne LM Studio pre výrobcu a model."""
from __future__ import annotations

import json
import threading
from collections import deque
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import cv2
import numpy as np
from PIL import Image, ImageOps

from . import accelerator, countries, plates
from . import scanner  # noqa: F401  (registruje HEIC opener)
from .config import cfg

_lock = threading.Lock()
_alpr = None
_alpr_key = None
_runtime = {}


def device_info() -> dict:
    """Rozlišuje dostupný ovládač a skutočne overené relácie ONNX."""
    hw = accelerator.hardware()
    runtime = _runtime
    requested = runtime.get("requested", cfg["recognition"]["use_gpu"])
    gpu = runtime.get("gpu", False)
    device = hw["gpu_name"] if gpu or (requested and not runtime and hw["available"]) else "CPU"
    return {**hw, "workers": accelerator.worker_count(), "ready": bool(runtime), "device": device,
            "requested": requested, "gpu": gpu, "provider": "pending", "detector": "", "ocr": "",
            "reason": "", **runtime}


def _build_alpr(r, provider):
    from fast_alpr import ALPR

    gpu = provider != accelerator.CPU
    providers = [accelerator.CPU]
    if provider == accelerator.CUDA:
        # Vynechaj zdĺhavé hľadanie konvolučných algoritmov pre každú veľkosť vstupu.
        providers.insert(0, (provider, {"cudnn_conv_algo_search": "HEURISTIC", "cudnn_conv_use_max_workspace": "0"}))
    elif gpu:
        providers.insert(0, provider)
    alpr = ALPR(
        detector_model=r["detector_model"], detector_conf_thresh=r["detector_conf"],
        detector_providers=providers, detector_sess_options=accelerator.session_options(gpu),
        ocr_model=r["ocr_model"], ocr_providers=providers, ocr_sess_options=accelerator.session_options(gpu),
    )
    if gpu:
        # Samotný zoznam balíkov nestačí. Over aj prvý beh oboch modelov,
        # lebo knižnica detektora mení chybu inferencie na prázdny zoznam značiek.
        for session in (alpr.detector.detector.model, alpr.ocr.ocr_model.model):
            entry = session.get_inputs()[0]
            shape = [n if isinstance(n, int) else 1 for n in entry.shape]
            dtype = {"tensor(float)": np.float32, "tensor(uint8)": np.uint8, "tensor(float16)": np.float16}
            session.run(None, {entry.name: np.zeros(shape, dtype=dtype[entry.type])})
            if provider not in session.get_providers():
                raise RuntimeError("Model beží na CPU.")
    return alpr


def get_alpr(use_gpu: bool | None = None):
    global _alpr, _alpr_key, _runtime
    r = cfg["recognition"]
    requested = r["use_gpu"] if use_gpu is None else use_gpu
    key = (r["detector_model"], r["ocr_model"], requested, r["detector_conf"])
    with _lock:
        if _alpr is None or _alpr_key != key:
            provider = accelerator.providers(requested)[0]
            reason = "GPU nie je dostupné, používam CPU." if requested and provider == accelerator.CPU else ""
            try:
                _alpr = _build_alpr(r, provider)
            except Exception:
                if provider == accelerator.CPU:
                    raise
                reason = "Test GPU zlyhal, oba modely pokračujú na CPU."
                provider = accelerator.CPU
                _alpr = _build_alpr(r, provider)
            _runtime = {"requested": requested, "gpu": provider != accelerator.CPU, "provider": provider,
                        "detector": provider, "ocr": provider, "reason": reason}
            _alpr_key = key
    return _alpr


def load_image(path: str, *, need_small: bool = True, need_pixels: bool = True):
    """Vráti (BGR ndarray, malý PIL obrázok pre LM Studio)."""
    max_side = int(cfg["recognition"]["max_side_px"] or 4000)
    if need_pixels and Path(path).suffix.lower() in (".jpg", ".jpeg"):
        # OpenCV aplikuje orientáciu JPEG a dekóduje priamo do BGR. fromfile
        # otvorí aj cesty s diakritikou na Windows.
        arr = cv2.imdecode(np.fromfile(path, dtype=np.uint8), cv2.IMREAD_COLOR)
        if arr is not None:
            h, w = arr.shape[:2]
            if max(h, w) > max_side:
                scale = max_side / max(h, w)
                arr = cv2.resize(arr, (max(1, round(w * scale)), max(1, round(h * scale))), interpolation=cv2.INTER_AREA)
            if not need_small:
                return arr, None
            h, w = arr.shape[:2]
            scale = min(1.0, 1600 / max(h, w))
            small = arr if scale == 1 else cv2.resize(arr, (max(1, round(w * scale)), max(1, round(h * scale))),
                                                       interpolation=cv2.INTER_AREA)
            return arr, Image.fromarray(cv2.cvtColor(small, cv2.COLOR_BGR2RGB))
    if not need_pixels:
        max_side = min(1600, max_side)
    with Image.open(path) as im:
        im.draft("RGB", (max_side, max_side))
        im = ImageOps.exif_transpose(im).convert("RGB")
        if max(im.size) > max_side:
            im.thumbnail((max_side, max_side), Image.LANCZOS)
        arr = cv2.cvtColor(np.asarray(im), cv2.COLOR_RGB2BGR) if need_pixels else None
        if need_small:
            im.thumbnail((1600, 1600))
        return arr, im if need_small else None


def _tiles(w: int, h: int):
    tw, th = int(w * 0.6), int(h * 0.6)
    for y0 in (0, h - th):
        for x0 in (0, w - tw):
            yield x0, y0, x0 + tw, y0 + th


def _overlap(a, b) -> float:
    """Spoločná plocha ako podiel menšieho z obdĺžnikov."""
    w, h = min(a[2], b[2]) - max(a[0], b[0]), min(a[3], b[3]) - max(a[1], b[1])
    return max(0, w) * max(0, h) / max(1, min((r[2] - r[0]) * (r[3] - r[1]) for r in (a, b)))


# Tri mierne odlišné výrezy tlmia citlivosť modelu na presnú hranicu tabuľky.
_MARGINS = (0.0, .03, .06)


def _infer(ocr, crops: list[np.ndarray]) -> tuple[np.ndarray, np.ndarray | None]:
    """Úplné rozdelenia pravdepodobností znakov a krajín. Knižnica vracia iba najlepší odhad."""
    from fast_plate_ocr.core.process import resize_image

    c = ocr.config
    gray = c.image_color_mode == "grayscale"
    batch = []
    for crop in crops:
        crop = cv2.cvtColor(crop, cv2.COLOR_BGR2GRAY if gray else cv2.COLOR_BGR2RGB)
        view = resize_image(crop, c.img_height, c.img_width, image_color_mode=c.image_color_mode,
                            keep_aspect_ratio=c.keep_aspect_ratio, interpolation_method=c.interpolation,
                            padding_color=c.padding_color)
        batch.append(np.asarray(view, np.uint8).reshape(c.img_height, c.img_width, 1 if gray else 3))
    outputs = [ocr.plate_output_name] + ([ocr.region_output_name] if ocr.has_region_head else [])
    found = ocr.model.run(outputs, {ocr.model.get_inputs()[0].name: np.stack(batch)})
    chars = found[0].reshape(len(crops), c.max_plate_slots, len(c.alphabet))
    return chars, found[1].reshape(len(crops), -1) if len(found) > 1 else None


def _text(chars: np.ndarray, config) -> str:
    return "".join(config.alphabet[i] for i in chars.argmax(1)).replace(config.pad_char, "")


def _two_rows(ocr, img: np.ndarray, box, text: str) -> bool:
    """Pri dvojriadkovej tabuľke sa každá polovica prečíta samostatne. Naklonená jednoriadková dá nezmysel."""
    x1, y1, x2, y2 = box
    if len(text) < 4 or (y2 - y1) < .36 * (x2 - x1) or y2 - y1 < 16:
        return False
    for split in (.46, .5):
        middle = y1 + int((y2 - y1) * split)
        chars, _ = _infer(ocr, [img[y1:middle, x1:x2], img[middle:y2, x1:x2]])
        if _text(chars[0], ocr.config) + _text(chars[1], ocr.config) == text:
            return True
    return False


def _read(ocr, img: np.ndarray, box) -> dict:
    """Spojené čítanie jednej tabuľky z niekoľkých výrezov."""
    H, W = img.shape[:2]
    x1, y1, x2, y2 = box
    crops = []
    for margin in _MARGINS:
        dx, dy = int((x2 - x1) * margin), int((y2 - y1) * margin)
        crops.append(img[max(0, y1 - dy):min(H, y2 + dy), max(0, x1 - dx):min(W, x2 + dx)])
    chars, regions = _infer(ocr, crops)
    config = ocr.config
    texts = [_text(c, config) for c in chars]
    # Priemer má zmysel len medzi rovnako zarovnanými čítaniami, rozhodne najčastejšie z nich.
    best = max(texts, key=lambda t: (texts.count(t), t == texts[0]))
    mean = np.mean([c for c, t in zip(chars, texts) if t == best], axis=0)
    slots = [row for row in mean if config.alphabet[int(row.argmax())] != config.pad_char]
    out = {
        "text": best, "conf": round(float(min((row.max() for row in slots), default=0.0)), 4),
        "chars": [[[config.alphabet[i], round(float(row[i]), 4)] for i in np.argsort(-row)[:4]
                   if config.alphabet[i] != config.pad_char] for row in slots],
        "region": None, "region_conf": 0.0, "votes": texts.count(best),
    }
    if regions is not None and config.plate_regions:
        share = regions.mean(0)
        order = np.argsort(-share)[:6]
        out["region"] = config.plate_regions[int(order[0])]
        out["region_conf"] = round(float(share[order[0]]), 4)
        out["regions"] = {countries.region_to_iso(config.plate_regions[int(i)]) or "": round(float(share[i]), 4)
                          for i in order}
    out["rows"] = 2 if _two_rows(ocr, img, box, best) else 1
    return out


def _simple(ocr, img: np.ndarray, box) -> dict:
    """Čítanie cez verejné rozhranie knižnice, ak sa jej vnútro v novšej verzii zmení."""
    x1, y1, x2, y2 = box
    result = ocr.predict(img[y1:y2, x1:x2])
    text = ((result.text if result else "") or "").replace("_", "").strip().upper()
    conf = result.confidence if result else 0.0
    if isinstance(conf, list):
        conf = min(conf[:max(1, len(text))], default=0.0)
    return {"text": text, "conf": round(float(conf or 0), 4), "region": getattr(result, "region", None),
            "region_conf": float(getattr(result, "region_confidence", 0) or 0)}


def _boxes(alpr, img: np.ndarray, window) -> list[tuple[tuple, float, bool]]:
    """Tabuľky v časti fotky ako (obdĺžnik v celej fotke, istota, odrezaná okrajom časti)."""
    H, W = img.shape[:2]
    x0, y0, x1, y1 = window
    part = img if (x0, y0, x1, y1) == (0, 0, W, H) else np.ascontiguousarray(img[y0:y1, x0:x1])
    out = []
    for found in alpr.detector.predict(part):
        b = found.bounding_box
        box = max(0, int(b.x1)) + x0, max(0, int(b.y1)) + y0, min(x1 - x0, int(b.x2)) + x0, min(y1 - y0, int(b.y2)) + y0
        if box[2] - box[0] < 4 or box[3] - box[1] < 4:
            continue
        near = max(2, round((x1 - x0) * .006))
        cut = (0 < x0 and box[0] - x0 <= near or x1 < W and x1 - box[2] <= near
               or 0 < y0 and box[1] - y0 <= near or y1 < H and y1 - box[3] <= near)
        out.append((box, float(found.confidence), cut))
    return out


def _refine(alpr, img: np.ndarray, box) -> tuple:
    """Malú tabuľku nájde znova zblízka. Detektor vidí fotku zmenšenú a pri nej vie odrezať krajné znaky."""
    H, W = img.shape[:2]
    w, h = box[2] - box[0], box[3] - box[1]
    if w > .16 * max(W, H):
        return box
    side = min(max(5 * w, 8 * h, 96), W, H)
    x0 = min(max(0, (box[0] + box[2] - side) // 2), W - side)
    y0 = min(max(0, (box[1] + box[3] - side) // 2), H - side)
    close = [b for b, _, cut in _boxes(alpr, img, (x0, y0, x0 + side, y0 + side)) if not cut and _overlap(b, box) > .5]
    return max(close, key=lambda b: _overlap(b, box) * (b[2] - b[0]), default=box)


def _search(alpr, img: np.ndarray) -> list[tuple[tuple, float]]:
    """Hľadanie malých tabuliek po častiach. Tabuľku na rozhraní častí treba nájsť celú, polovica by dala inú ŠPZ."""
    H, W = img.shape[:2]
    whole, cut = [], []
    for window in _tiles(W, H):
        for box, conf, partial in _boxes(alpr, img, window):
            (cut if partial else whole).append((box, conf))
    tw, th = int(W * .6), int(H * .6)
    for box, conf in cut:
        if any(_overlap(box, other) > .5 for other, _ in whole):
            continue
        x0 = min(max(0, (box[0] + box[2] - tw) // 2), W - tw)
        y0 = min(max(0, (box[1] + box[3] - th) // 2), H - th)
        again = [(b, c) for b, c, partial in _boxes(alpr, img, (x0, y0, x0 + tw, y0 + th)) if not partial and _overlap(b, box) > .5]
        if not again:
            # Tabuľka je širšia než časť. Spoj kusy zo susedných častí.
            parts = [b for b, _ in cut if _overlap(b, box) > .05]
            if len(parts) > 1:
                again = [((min(p[0] for p in parts), min(p[1] for p in parts), max(p[2] for p in parts), max(p[3] for p in parts)), conf)]
        whole += again
    out = []
    for box, conf in sorted(whole, key=lambda f: -f[1]):
        if not any(_overlap(box, other) > .5 for other, _ in out):
            out.append((box, conf))
    return out


def _item(alpr, img: np.ndarray, box, conf: float) -> dict:
    H, W = img.shape[:2]
    try:
        item = _read(alpr.ocr.ocr_model, img, box)
    except (AttributeError, ImportError, KeyError, TypeError):
        item = _simple(alpr.ocr, img, box)
    x1, y1, x2, y2 = box
    item.update(det_conf=round(conf, 4), bbox=[round(x1 / W, 5), round(y1 / H, 5), round(x2 / W, 5), round(y2 / H, 5)],
                area=(x2 - x1) * (y2 - y1))
    return item


def detect_plates(img: np.ndarray, use_gpu: bool | None = None) -> list[dict]:
    alpr = get_alpr(use_gpu)
    H, W = img.shape[:2]
    items = [_item(alpr, img, _refine(alpr, img, box), conf) for box, conf, _ in _boxes(alpr, img, (0, 0, W, H))]
    if not any(len(i["text"]) >= 2 for i in items) and cfg["recognition"].get("tile_fallback", True):
        items += [_item(alpr, img, _refine(alpr, img, box), conf) for box, conf in _search(alpr, img)]
    return items


def best_plate(items: list[dict]) -> dict | None:
    good = [i for i in items if len(i["text"]) >= 2]
    if not good:
        return None
    return max(good, key=lambda i: i["area"] * i["det_conf"] * (0.5 + 0.5 * i["conf"]))


def decide_country(item: dict, loc_country: str | None) -> tuple[str | None, float]:
    """Krajina z rozdelenia modelu, tvaru značky a miesta fotenia."""
    text = item.get("text") or ""
    loc = (loc_country or "").upper() or None
    if isinstance(item.get("regions"), dict):
        return plates.choose_country(item["regions"], text, item.get("chars"), loc, cfg.get("home_country"))
    # Staršie uložené výsledky majú iba najlepší odhad modelu.
    iso = countries.region_to_iso(item.get("region"))
    rc = float(item.get("region_conf") or 0)
    loc_ok = plates.matches(loc, text)
    if iso and iso == loc and loc_ok:
        return iso, max(rc, 0.95)
    if iso and rc >= 0.5:
        return iso, rc
    if loc_ok:
        return loc, max(rc, 0.65) if iso == loc else 0.65
    if iso:
        return iso, rc
    return (loc, 0.3) if loc else (None, 0.0)


def interpret(item: dict, loc_country: str | None = None) -> dict:
    """Polia fotky podľa jednej prečítanej tabuľky. Zámeny ako O a 0 opraví podľa tvaru, pôvodné čítanie ponúkne."""
    iso, country_conf = decide_country(item, loc_country)
    fields = {"plate": item["text"], "plate_conf": item["conf"], "plate_alt": None, "plate_country": iso,
              "country_conf": round(country_conf, 3), "bbox": json.dumps(item["bbox"]), "plate_rows": item.get("rows") or 1}
    reading = plates.read(iso, item["text"], item.get("chars"))
    if reading.changed and reading.score >= .05:
        likely = reading.score >= .15
        fields["plate"] = reading.text if likely else item["text"]
        fields["plate_alt"] = item["text"] if likely else reading.text
        fields["plate_conf"] = round(min(item["conf"], .5 + reading.score / 2), 4)
    return fields


def _prefetch(rows, workers: int, *, need_small: bool = True, need_pixels: bool = True):
    """Načítava obrázky paralelne, ale s obmedzenou frontou (šetrí RAM pri 15 000 fotkách)."""
    def load(row):
        try:
            return row, load_image(row["src_path"], need_small=need_small, need_pixels=need_pixels), None
        except Exception as e:  # noqa: BLE001
            return row, None, str(e)

    workers = accelerator.worker_count(workers)
    with ThreadPoolExecutor(max_workers=workers) as ex:
        q: deque = deque()
        it = iter(rows)
        for row in it:
            q.append(ex.submit(load, row))
            if len(q) >= workers * 2:
                break
        while q:
            fut = q.popleft()
            nxt = next(it, None)
            if nxt is not None:
                q.append(ex.submit(load, nxt))
            yield fut.result()
