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

from . import accelerator, countries, db, lmstudio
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


def _item(res, ox: int, oy: int, W: int, H: int) -> dict | None:
    ocr = res.ocr
    text = ((ocr.text if ocr else "") or "").replace("_", "").strip().upper()
    conf = 0.0
    if ocr is not None:
        c = ocr.confidence
        if isinstance(c, list):
            vals = c[: max(1, len(text))]
            conf = float(min(vals)) if vals else 0.0
        else:
            conf = float(c or 0)
    b = res.detection.bounding_box
    x1, y1, x2, y2 = b.x1 + ox, b.y1 + oy, b.x2 + ox, b.y2 + oy
    return {
        "text": text, "conf": round(conf, 4),
        "region": getattr(ocr, "region", None) if ocr else None,
        "region_conf": float(getattr(ocr, "region_confidence", 0) or 0) if ocr else 0.0,
        "det_conf": round(float(res.detection.confidence), 4),
        "bbox": [round(max(0, x1) / W, 5), round(max(0, y1) / H, 5), round(min(W, x2) / W, 5), round(min(H, y2) / H, 5)],
        "area": max(0, x2 - x1) * max(0, y2 - y1),
    }


def detect_plates(img: np.ndarray, use_gpu: bool | None = None) -> list[dict]:
    alpr = get_alpr(use_gpu)
    H, W = img.shape[:2]
    items = [i for i in (_item(r, 0, 0, W, H) for r in alpr.predict(img)) if i]
    if not any(len(i["text"]) >= 2 for i in items) and cfg["recognition"].get("tile_fallback", True):
        seen = set()
        for x0, y0, x1, y1 in _tiles(W, H):
            for r in alpr.predict(np.ascontiguousarray(img[y0:y1, x0:x1])):
                it = _item(r, x0, y0, W, H)
                if it and it["text"] not in seen:
                    seen.add(it["text"])
                    items.append(it)
    return items


def best_plate(items: list[dict]) -> dict | None:
    good = [i for i in items if len(i["text"]) >= 2]
    if not good:
        return None
    return max(good, key=lambda i: i["area"] * i["det_conf"] * (0.5 + 0.5 * i["conf"]))


def decide_country(item: dict, loc_country: str | None) -> tuple[str | None, float]:
    iso = countries.region_to_iso(item.get("region"))
    rc = float(item.get("region_conf") or 0)
    plate = item.get("text") or ""
    loc = (loc_country or "").upper() or None
    loc_ok = bool(loc and countries.plate_matches(loc, plate))
    if iso and loc and iso == loc and loc_ok:
        return iso, max(rc, 0.95)
    if iso and rc >= 0.5:
        return iso, rc
    if loc_ok:
        return loc, max(rc, 0.65) if iso == loc else 0.65
    if iso:
        return iso, rc
    if loc:
        return loc, 0.3
    return None, 0.0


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


def merge_lm(fields: dict, lm: dict, current: dict) -> None:
    if lm.get("make"):
        fields["make"] = lm["make"]
        fields["model"] = lm.get("model") or ""
        fields["car_src"] = "lm"
    lp = lm.get("plate") or ""
    plate = fields.get("plate", current.get("plate")) or ""
    pconf = fields.get("plate_conf", current.get("plate_conf")) or 0
    if lp:
        if lp == plate:
            fields["plate_conf"] = max(pconf, 0.95)
            fields["plate_alt"] = None
        elif not plate:
            fields["plate"] = lp
            fields["plate_conf"] = round(0.6 * min(1.0, max(0.0, lm.get("confidence", 0.5))), 3)
        else:
            fields["plate_alt"] = lp
    lc = lm.get("country") or ""
    cc = fields.get("plate_country", current.get("plate_country")) or ""
    cconf = fields.get("country_conf", current.get("country_conf")) or 0
    if lc and lc in countries.COUNTRIES:
        if lc == cc:
            fields["country_conf"] = max(cconf, 0.9)
        elif not cc or cconf < 0.5:
            fields["plate_country"] = lc
            fields["country_conf"] = 0.6


def analyze(job, scope: str = "new", ids: list[int] | None = None, use_alpr: bool = True,
            use_lm: bool | None = None, use_gpu: bool | None = None) -> None:
    lm_cfg = cfg["lmstudio"]
    use_lm = lm_cfg["enabled"] if use_lm is None else use_lm
    if scope == "ids":
        rows = db.q(f"SELECT * FROM photos WHERE id IN ({','.join('?' * len(ids))}) AND stage<>'new' ORDER BY id", ids) if ids else []
    elif scope == "all":
        rows = db.q("SELECT * FROM photos WHERE stage IN ('scanned','analyzed','error') AND review='pending' AND sha256 IS NOT NULL ORDER BY id")
    elif scope == "lm_missing":
        use_alpr, use_lm = False, True
        rows = db.q("SELECT * FROM photos WHERE stage='analyzed' AND review<>'skip' "
                    "AND (COALESCE(make,'')='' OR COALESCE(model,'')='') "
                    "AND (dup_kind IS NULL OR dup_kind='same_plate') ORDER BY id")
    else:
        rows = db.q("SELECT * FROM photos WHERE stage='scanned' ORDER BY id")
    job.total = len(rows)
    if not rows:
        job.message = "Nie je čo rozpoznávať."
        return
    lm_warning = ""
    if use_lm:
        chk = lmstudio.check()
        if not chk["ok"]:
            if not use_alpr:
                raise RuntimeError(f"LM Studio nie je dostupné ({lm_cfg['url']}): {chk['error']}")
            lm_warning = " LM Studio nebolo dostupné."
            use_lm = False
    if use_alpr:
        job.message = "Načítavam modely rozpoznávania…"
        get_alpr(use_gpu)
    n_ok = n_plate = n_lm = lm_errors = 0
    workers = 0 if use_gpu is True else cfg["recognition"].get("prefetch_workers", 0)
    for row, loaded, err in _prefetch(rows, workers, need_small=use_lm, need_pixels=use_alpr):
        job.check()
        pid = row["id"]
        if loaded is None:
            db.update(pid, stage="error", error=f"Nedá sa otvoriť: {err}")
            job.step(1)
            continue
        img, small = loaded
        fields: dict = {}
        try:
            if use_alpr:
                items = detect_plates(img, use_gpu)
                best = best_plate(items)
                fields["plates_json"] = json.dumps(items, ensure_ascii=False)
                if best:
                    iso, cconf = decide_country(best, row.get("loc_country"))
                    fields.update(plate=best["text"], plate_conf=best["conf"], plate_country=iso,
                                  country_conf=round(cconf, 3), bbox=json.dumps(best["bbox"]), plate_alt=None)
                    n_plate += 1
                else:
                    fields.update(plate="", plate_conf=0, plate_country=row.get("loc_country"),
                                  country_conf=0.3 if row.get("loc_country") else 0, bbox=None, plate_alt=None)
            if use_lm and (not lm_cfg.get("only_missing_make") or not row.get("make") or scope == "lm_missing"):
                try:
                    lm = lmstudio.analyze(small, fields.get("plate", row.get("plate") or ""))
                    if not lm:
                        raise ValueError("Odpoveď neobsahuje údaje o aute.")
                    if scope == "lm_missing":
                        # Doplnenie údajov o aute nesmie meniť posúdenú ŠPZ ani krajinu.
                        if not row.get("make") and lm.get("make"):
                            fields["make"] = lm["make"]
                        same_make = not row.get("make") or row["make"].casefold() == (lm.get("make") or "").casefold()
                        if not row.get("model") and lm.get("model") and same_make:
                            fields["model"] = lm["model"]
                        if fields:
                            fields["car_src"] = "lm"
                    else:
                        merge_lm(fields, lm, row)
                    if "make" in fields or "model" in fields:
                        n_lm += 1
                except Exception as e:  # noqa: BLE001
                    lm_errors += 1
                    if not lm_warning:
                        lm_warning = f" LM Studio: {e}"
            if use_alpr:
                fields.update(stage="analyzed", error=None)
            # Nezadržiavať zámok databázy počas ďalšieho volania LM Studia.
            if fields:
                db.update(pid, **fields)
            n_ok += 1
        except Exception as e:  # noqa: BLE001
            db.update(pid, stage="error", error=f"Rozpoznávanie zlyhalo: {e}")
        job.step(1, f"Spracované {job.done + 1}/{job.total}")
    job.message = f"Hotovo: spracované {n_ok}/{job.total}."
    if use_alpr:
        job.message += f" ŠPZ nájdená na {n_plate} fotkách."
        if _runtime.get("reason"):
            job.message += " " + _runtime["reason"]
    if use_lm:
        job.message += f" Doplnené autá: {n_lm}, chyby LM Studia: {lm_errors}."
    job.message += lm_warning
