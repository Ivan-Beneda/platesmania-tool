"""Rozpoznanie jedného vozidla z výrezu okolo ŠPZ. Bez sieťových volaní.

Modely, licencie a spôsob inštalácie sú popísané v data/models/MODELS.md.
Skóre vyjadruje istotu v rámci katalógu, nie overenú presnosť na nových fotkách.
"""
from __future__ import annotations

import json
import re
import threading
import unicodedata
from functools import lru_cache
from pathlib import Path

import numpy as np
from PIL import Image, ImageOps

from . import accelerator
from .config import cfg

_ROOT = Path(__file__).resolve().parents[1] / "data" / "models"
_FILES = ("vehicle-117.onnx", "vision_model_fp16.onnx", "vehicle-names.npz")
_lock = threading.Lock()
_device = ""
_error = ""
_gpu_failed = False


def status() -> dict:
    """Kontrola bez spustenia modelov pri štarte aplikácie."""
    missing = [name for name in _FILES if not (_ROOT / name).is_file()]
    error = "Chýbajú modely vozidiel. Spustite uv run --script tools/install_vehicle.py." if missing else _error
    return {"ready": not error, "device": _device or "auto", "model": "SigLIP 2 + ConvNeXt",
            "classes": 574, "error": error, "missing": missing}


def key(value) -> str:
    """Porovnanie názvov bez diakritiky, medzier a pomlčiek."""
    text = unicodedata.normalize("NFKD", value or "").casefold()
    return re.sub("[^a-z0-9]", "", text)


@lru_cache(maxsize=1)
def _catalog() -> frozenset[tuple[str, str]]:
    path = _ROOT / "vehicles.txt"
    lines = path.read_text(encoding="utf-8").splitlines() if path.is_file() else []
    return frozenset((key(make), key(model)) for make, *models in (line.split("|") for line in lines) for model in models)


def known(make: str, model: str) -> bool:
    """Pozná lokálny katalóg tento model? Pri neznámom nemôže posúdiť odpoveď AI."""
    return (key(make), key(model)) in _catalog()


@lru_cache(maxsize=1)
def _load(use_gpu: bool):
    import onnxruntime as ort

    providers = accelerator.providers(use_gpu)
    gpu = providers[0] != accelerator.CPU
    options = accelerator.session_options(gpu)
    euro = ort.InferenceSession(str(_ROOT / _FILES[0]), sess_options=options, providers=providers)
    labels = json.loads(euro.get_modelmeta().custom_metadata_map["classes"])
    labels = [tuple(item.split("|", 1)) for item in labels]
    # FP16 vyžaduje na CUDA fúziu LayerNorm. Na CPU má spoľahlivý výsledok základná optimalizácia.
    if not gpu:
        options.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_BASIC
    vision = ort.InferenceSession(str(_ROOT / _FILES[1]), sess_options=options, providers=providers)
    with np.load(_ROOT / _FILES[2], allow_pickle=False) as data:
        names = [tuple(row) for row in data["names"].tolist()]
        vectors = data["vectors"]
    if len(labels) != 117 or vectors.shape != (len(names), 768) or not np.isfinite(vectors).all():
        raise ValueError("Chybný katalóg vozidiel.")
    # Aj funkčný ovládač môže počítať FP16 nesprávne. Overíme výsledok na nulovom vstupe.
    zero = np.zeros((1, 3, 224, 224), dtype=np.float32)
    probe = vision.run(["pooler_output"], {"pixel_values": zero})[0]
    if not np.allclose(probe[0, :4], [.03674, -.19287, -.01199, -.20715], atol=.02):
        raise RuntimeError("Kontrolný výpočet obrazového modelu zlyhal.")
    return euro, labels, vision, names, vectors


def _models(use_gpu):
    global _device, _error, _gpu_failed
    with _lock:
        use_gpu = use_gpu and not _gpu_failed
        try:
            try:
                models = _load(use_gpu)
            except Exception:
                if not use_gpu:
                    raise
                models = _load(False)
                _gpu_failed = True
            _device = models[2].get_providers()[0].removesuffix("ExecutionProvider")
            _error = ""
            return models
        except Exception as exc:
            _error = f"Model vozidiel nie je dostupný. {str(exc)[:180]}"
            raise RuntimeError(_error) from exc


def _views(image, bbox):
    """Stred vozidla leží spravidla nad tabuľkou. Druhý výrez zachytí aj širšiu karosériu."""
    w, h = image.size
    if bbox is None:
        return [ImageOps.fit(image, (min(w, h),) * 2)]
    if len(bbox) != 4 or any(not isinstance(value, (int, float)) for value in bbox):
        return []
    x1, y1, x2, y2 = bbox
    if not (0 <= x1 < x2 <= 1 and 0 <= y1 < y2 <= 1):
        return []
    cx, cy = (x1 + x2) * w / 2, (y1 + y2) * h / 2
    width = max((x2 - x1) * w, min(3 * (y2 - y1) * h, 1.5 * (x2 - x1) * w))
    if width < 24:
        return []
    crops = {}
    for factor, anchor in ((3.5, .65), (4.4, .72)):
        side = min(w, h, int(factor * width))
        left = round(max(0, min(w - side, cx - side / 2)))
        top = round(max(0, min(h - side, cy - side * anchor)))
        box = left, top, left + side, top + side
        crops[box] = image.crop(box)
    return list(crops.values())


def _softmax(logits):
    exp = np.exp(logits - logits.max())
    return exp / exp.sum()


def _decision(names, scores, threshold):
    """Prijmi len zhodné výsledky výrezov. Pri neistom modeli posúď značku samostatne."""
    probs = np.mean(scores, axis=0)
    order = np.argsort(-probs)
    best = order[0]
    make, model = names[best]
    alternatives = [{"make": names[i][0], "model": names[i][1], "confidence": round(float(probs[i]), 4)}
                    for i in order[:3] if names[i][0]]
    out = {"make": "", "model": "", "confidence": 0.0, "alternatives": alternatives, "source": "vehicle"}
    if not make or any(names[p.argmax()][0] != make for p in scores):
        return out
    if probs[best] >= threshold and all(p.argmax() == best and p[best] >= .6 for p in scores):
        out.update(make=make, model=model, confidence=round(float(probs[best]), 4))
    else:
        total = sum(float(p) for (brand, _), p in zip(names, probs) if brand == make)
        if total >= .9:
            out.update(make=make, confidence=round(min(1., total), 4))
    return out


def predict(img: Image.Image, bbox: list | None = None, use_gpu: bool | None = None) -> dict:
    """bbox je normalizované [x1, y1, x2, y2] ŠPZ na obrázku otočenom podľa EXIF."""
    empty = {"make": "", "model": "", "confidence": 0.0, "alternatives": [], "source": "vehicle"}
    if min(img.size) < 96 or not all((_ROOT / name).is_file() for name in _FILES):
        return empty
    crops = _views(img.convert("RGB"), bbox)
    if not crops:
        return empty
    euro, labels, vision, names, vectors = _models(cfg["recognition"]["use_gpu"] if use_gpu is None else use_gpu)
    scores = []
    similarities = []
    for crop in crops:
        arr = np.asarray(crop.resize((224, 224), Image.Resampling.BILINEAR), dtype=np.float32)
        pixels = np.ascontiguousarray((arr / 127.5 - 1).transpose(2, 0, 1)[None])
        v = vision.run(["pooler_output"], {"pixel_values": pixels})[0][0]
        sim = vectors @ (v / max(float(np.linalg.norm(v)), 1e-8))
        if not np.isfinite(sim).all():
            return empty
        # Naučená logit_scale zo základného modelu Google SigLIP 2. Konštantný posun sa v softmax vyruší.
        scores.append(_softmax(sim * np.exp(4.72445345)))
        similarities.append(float(sim.max()))
    if any(not names[p.argmax()][0] for p in scores):
        return empty
    result = _decision(names, scores, .8 if bbox else .9)
    if min(similarities) < .10:
        result.update(make="", model="", confidence=0.0)
    if result["model"] or not bbox:
        return result

    # Samostatná kontrola európskym modelom. Skóre rôznych sietí nesčítavame.
    narrow = []
    for crop in crops:
        rgb = np.asarray(crop.resize((224, 224), Image.Resampling.BICUBIC), np.float32) / 255
        data = (rgb - [.485, .456, .406]) / [.229, .224, .225]
        pixels = np.ascontiguousarray(data.transpose(2, 0, 1)[None], dtype=np.float32)
        narrow.append(_softmax(euro.run(["logits"], {"images": pixels})[0][0]))
    second = _decision(labels, narrow, .90)
    for item in [second, *second["alternatives"]]:
        item["make"] = {"Citroen": "Citroën", "Skoda": "Škoda", "Mini": "MINI"}.get(item["make"], item["make"])
    if second["make"] and any(option["make"] == second["make"] for option in result["alternatives"]):
        if not result["make"] or result["make"] == second["make"]:
            return second
    return result
