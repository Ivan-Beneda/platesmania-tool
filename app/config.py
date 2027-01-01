"""Konfigurácia – uložená v config.json v koreňovom priečinku projektu."""
from __future__ import annotations

import copy
import json
import os
import re
import threading
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
CONFIG_PATH = Path(os.environ.get("PLATESMANIA_CONFIG") or ROOT / "config.json")

DEFAULTS: dict = {
    "data_dir": "data",
    "output_dir": "",  # prázdne = data/export
    "filename_pattern": "{date}_{country}_{plate}_{make}_{model}_{id}",
    "subfolder_pattern": "",  # napr. "{country}" alebo "{date_ym}"
    "description_template": "{make} {model}, ŠPZ {plate} ({country_name}). Odfotené {date_dmy}{place_part}.",
    "max_upload_mb": 6.0,
    "max_side_px": 0,
    "jpeg_quality": 92,
    "recognition": {
        "detector_model": "yolo-v9-t-640-license-plate-end2end",
        "ocr_model": "cct-s-v2-global-model",
        "use_gpu": True,  # ak je GPU dostupné, inak CPU
        "detector_conf": 0.35,
        "min_plate_conf": 0.70,
        "min_country_conf": 0.60,
        "tile_fallback": True,
        "max_side_px": 4000,
        "prefetch_workers": 0,  # 0 = automaticky podľa CPU a voľnej pamäte
    },
    "lmstudio": {
        "enabled": False,
        "url": "http://localhost:1234/v1",
        "model": "",
        "timeout_s": 120,
        "image_max_side": 1280,
        "only_missing_make": True,
    },
    "duplicates": {
        "phash_threshold": 6,
        "flag_same_plate": True,
    },
    "upload": {
        "base_url": "https://platesmania.com",
        "add_path": "/add",
        "login_path": "/login",
        "browser_channel": "",  # "" = Chromium z Playwright, "chrome" alebo "msedge"
        "auto_submit": False,
        "min_interval_s": 90,
        "max_per_hour": 30,
        "max_per_day": 150,
        "submit_timeout_s": 120,
        "skip_duplicates": True,
        "submit_selector": "form button[type=submit], form input[type=submit]",
        "success_selector": "",
        "success_url_regex": "",
        "error_selector": ".alert-danger, .error, .errors",
        "fields": [
            {"key": "file", "type": "file", "selector": "input[type=file]", "value": "{file}", "required": True},
            {"key": "country", "type": "select", "selector": "select[name*=country i], select[name*=ctry i]",
             "value": "{country_pm}|{country_name}|{country}", "required": False, "wait_options_ms": 3000},
            {"key": "plate", "type": "text",
             "selector": "input[name*=nomer i], input[name*=plate i], input[name*=number i]",
             "value": "{plate}", "required": True},
            {"key": "make", "type": "select", "selector": "select[name*=marka i], select[name*=brand i], select[name*=make i]",
             "value": "{make}", "required": False, "wait_options_ms": 4000},
            {"key": "model", "type": "select", "selector": "select[name*=model i]",
             "value": "{model}", "required": False, "wait_options_ms": 6000},
            {"key": "date", "type": "text", "selector": "input[name*=date i]", "value": "{date_dmy}", "required": False},
            {"key": "place", "type": "text", "selector": "input[name*=place i], input[name*=city i], input[name*=location i]",
             "value": "{place}", "required": False},
            {"key": "comment", "type": "text", "selector": "textarea", "value": "", "required": False},
        ],
    },
}

_lock = threading.Lock()


def _merge(base: dict, over: dict) -> dict:
    out = copy.deepcopy(base)
    for k, v in over.items():
        if isinstance(v, dict) and isinstance(out.get(k), dict):
            out[k] = _merge(out[k], v)
        else:
            out[k] = v
    return out


def _validate(data: dict) -> None:
    def check_types(obj, defaults):
        for key, default in defaults.items():
            value = obj[key]
            types = (float, int) if type(default) is float else (type(default),)
            if type(value) not in types:
                raise ValueError(f"Nesprávny typ hodnoty v nastavení „{key}“.")
            if isinstance(default, dict):
                check_types(value, default)
    check_types(data, DEFAULTS)
    up = data["upload"]
    if data["max_upload_mb"] <= 0 or data["max_side_px"] < 0 or not 1 <= data["jpeg_quality"] <= 100:
        raise ValueError("Skontrolujte veľkosť a kvalitu fotiek.")
    if min(up["min_interval_s"], up["max_per_day"], up["max_per_hour"]) < 0 or up["submit_timeout_s"] <= 0:
        raise ValueError("Skontrolujte limity nahrávania a čas čakania.")
    rec = data["recognition"]
    if not all(0 <= rec[key] <= 1 for key in ("min_plate_conf", "min_country_conf", "detector_conf")):
        raise ValueError("Hranice istoty musia byť medzi 0 a 1.")
    if rec["prefetch_workers"] < 0 or not 0 <= data["duplicates"]["phash_threshold"] <= 64:
        raise ValueError("Skontrolujte počet pracovníkov a citlivosť duplicít.")
    if not up["add_path"].startswith("/") or not up["login_path"].startswith("/"):
        raise ValueError("Cesta formulára aj prihlásenia musí začínať lomkou.")
    try:
        re.compile(up["success_url_regex"])
    except re.error as exc:
        raise ValueError(f"Neplatný výraz pre URL úspechu – {exc}") from exc
    for field in up["fields"]:
        if not isinstance(field, dict) or field.get("type", "text") not in (
                "file", "text", "type", "select", "checkbox", "click", "wait", "wait_for"):
            raise ValueError("Neplatný typ poľa v mapovaní.")
        if field.get("enabled", True) and field.get("type") != "wait" and not field.get("selector"):
            raise ValueError("Každé aktívne pole v mapovaní potrebuje selektor.")


class Config:
    def __init__(self) -> None:
        self.data: dict = {}
        self.load()

    def load(self) -> None:
        with _lock:
            user = {}
            if CONFIG_PATH.exists():
                try:
                    user = json.loads(CONFIG_PATH.read_text(encoding="utf-8"))
                except Exception:
                    user = {}
            self.data = _merge(DEFAULTS, user)
        if not CONFIG_PATH.exists():
            self.save()

    def save(self, new: dict | None = None) -> None:
        with _lock:
            updated = _merge(self.data, new) if new is not None else self.data
            _validate(updated)
            tmp = CONFIG_PATH.with_suffix(".json.tmp")
            tmp.write_text(json.dumps(updated, ensure_ascii=False, indent=2), encoding="utf-8")
            tmp.replace(CONFIG_PATH)
            self.data = updated

    def __getitem__(self, key):
        return self.data[key]

    def get(self, key, default=None):
        return self.data.get(key, default)

    # --- odvodené cesty ---
    @property
    def data_dir(self) -> Path:
        p = Path(self.data["data_dir"])
        if not p.is_absolute():
            p = ROOT / p
        p.mkdir(parents=True, exist_ok=True)
        return p

    @property
    def output_dir(self) -> Path:
        o = self.data.get("output_dir") or ""
        p = Path(o) if o else self.data_dir / "export"
        if not p.is_absolute():
            p = ROOT / p
        p.mkdir(parents=True, exist_ok=True)
        return p


cfg = Config()
