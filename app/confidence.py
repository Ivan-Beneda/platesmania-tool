"""Posúdenie práve spracovanej fotky pred jej automatickým schválením."""

from __future__ import annotations

import json
import unicodedata

from . import countries, learning, plates, recognize, rules
from .config import cfg

# Formulár týchto krajín je vyskúšaný. Ostatné treba najprv raz odoslať ručne.
_VERIFIED = {"SK", "CZ"}


def _score(value, minimum=0.0) -> bool:
    return type(value) in (float, int) and minimum <= value <= 1


def _name(value) -> str:
    if not isinstance(value, str):
        return ""
    text = unicodedata.normalize("NFKD", value).casefold()
    return "".join(ch for ch in text if not unicodedata.combining(ch) and not ch.isspace() and ch != "-")


def _same_car(row, prediction) -> bool:
    return all(_name(row.get(k)) and _name(row[k]) == _name(prediction.get(k)) for k in ("make", "model"))


def _box(value):
    if isinstance(value, str):
        try:
            value = json.loads(value)
        except ValueError:
            return None
    if isinstance(value, (tuple, list)) and len(value) == 4 and all(_score(v) for v in value):
        x1, y1, x2, y2 = value
        if x1 < x2 and y1 < y2:
            return value
    return None


def _same_target(a, b) -> bool:
    # Pri opakovanom čítaní z výrezu môže mať tá istá tabuľka mierne iný rámček.
    if not a or not b:
        return False
    w = max(0, min(a[2], b[2]) - max(a[0], b[0]))
    h = max(0, min(a[3], b[3]) - max(a[1], b[1]))
    area = min((x2 - x1) * (y2 - y1) for x1, y1, x2, y2 in (a, b))
    return w * h >= area / 2


def review_reason(row: dict, detail: dict, mode: str) -> str:
    """Prázdny reťazec povoľuje schválenie. Funkcia nič nezapisuje ani neodosiela."""
    if mode not in ("local", "ai") or not isinstance(row, dict) or not isinstance(detail, dict):
        return "Chýbajú podklady na automatické schválenie."
    if row.get("review") != "pending" or row.get("upload_status") != "none":
        return "Fotka už má stav kontroly alebo nahrávania."
    if row.get("stage") != "analyzed" or row.get("error") or detail.get("error"):
        return "Rozpoznanie fotky sa nedokončilo."
    if row.get("dup_kind") or row.get("dup_of") is not None:
        return "Možná duplicita alebo rovnaká ŠPZ na inej fotke."
    if row.get("plate_alt") or detail.get("country_alt"):
        return "Výsledky čítania ŠPZ alebo krajiny sa nezhodujú."
    if detail.get("other") or detail.get("shorter"):
        return "Skontrolujte rozdielne odhady výrobcu alebo modelu."

    plate, country = row.get("plate"), row.get("plate_country")
    if not plate or not country:
        return "Chýba ŠPZ alebo jej krajina."
    if not isinstance(country, str) or country not in countries.COUNTRIES:
        return "Skontrolujte krajinu ŠPZ."
    if not isinstance(plate, str) or not plates.standard(country, plate) or rules.plate_kind(row) != "standard":
        return "Skontrolujte formát a typ ŠPZ."
    if country not in _VERIFIED and not learning.known("trusted", country):
        return f"Prvú fotku s krajinou {countries.name_sk(country)} odošlite ručne. Nástroj sa tým naučí vyplniť jej formulár."
    if len(plates.groupings(country, plate)) != 1:
        return "ŠPZ sa dá rozdeliť do polí viacerými spôsobmi."

    items = detail.get("items")
    if not isinstance(items, list) or not items:
        return "Na fotke sa nepodarilo prečítať ŠPZ."
    if not all(isinstance(item, dict) and isinstance(item.get("text"), str)
               and _score(item.get("conf")) and _score(item.get("det_conf"))
               and type(item.get("area")) in (float, int) and 0 < item["area"] < float("inf")
               and isinstance(item.get("region") or "", str) for item in items):
        return "Výsledok detekcie ŠPZ je neúplný."
    best = recognize.best_plate(items)
    if not best or best["text"] != plate:
        return "Aktuálne čítanie nepotvrdilo uloženú ŠPZ."
    box = _box(best.get("bbox"))
    if not box or (row.get("bbox") and not _same_target(box, _box(row["bbox"]))):
        return "Skontrolujte označený výrez ŠPZ."
    for item in items:
        if item["text"] not in ("", plate) or not _same_target(box, _box(item.get("bbox"))):
            return "Na fotke je viac možných ŠPZ."
        if countries.region_to_iso(item.get("region")) not in (None, country):
            return "Rozpoznaná krajina sa líši od uloženej."

    rec = cfg["recognition"]
    min_plate = max(0.90, rec["min_plate_conf"])
    min_country = max(0.80, rec["min_country_conf"])
    if best["det_conf"] < rec["detector_conf"]:
        return "Neistá poloha ŠPZ na fotke."
    if not _score(best["conf"], min_plate) or not _score(row.get("plate_conf"), min_plate):
        return f"Istota čítania ŠPZ nedosahuje {min_plate * 100:g} %."
    # Unknown môže mať skóre blízke 1. Samotné miesto fotenia krajinu ŠPZ nepotvrdzuje.
    if countries.region_to_iso(best.get("region")) != country or not _score(best.get("region_conf"), 0.50):
        return "Rozpoznávanie nepotvrdilo krajinu ŠPZ."
    location = row.get("loc_country")
    _, country_conf = recognize.decide_country(best, location if isinstance(location, str) else None)
    if not _score(country_conf, min_country) or not _score(row.get("country_conf"), min_country):
        return f"Istota krajiny ŠPZ nedosahuje {min_country * 100:g} %."

    local = detail.get("local")
    if not isinstance(local, dict) or not _same_car(row, local):
        return "Lokálne rozpoznanie nepotvrdilo výrobcu aj model vozidla."
    if not _score(local.get("confidence"), 0.90):
        return "Istota lokálneho rozpoznania vozidla nedosahuje 90 %."
    if mode == "ai":
        ai = detail.get("ai")
        if not isinstance(ai, dict) or not _score(ai.get("confidence"), 0.90):
            return "Chýba potvrdenie AI s istotou aspoň 90 %."
        if ai.get("plate") != plate or ai.get("country") != country or not _same_car(row, ai):
            return "AI nepotvrdila rovnakú ŠPZ, krajinu, výrobcu a model."
    for check in rules.checks(row):
        if check["level"] in ("bad", "warn"):
            return f"{check['text']}. {check['hint']}".strip()
    return ""
