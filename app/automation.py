"""Spoločný postup pre jednu fotku aj celý výber. Odosielanie je samostatný krok."""
from __future__ import annotations

import json
import re
import unicodedata
from urllib.parse import urlsplit

from . import countries, db, duplicates, lmstudio, recognize, scanner
from .config import cfg
from .jobs import Cancelled


def _local_server() -> bool:
    url = urlsplit(cfg["lmstudio"]["url"])
    return url.scheme in ("http", "https") and url.hostname in ("localhost", "127.0.0.1", "::1")


def hardware():
    from . import vehicle
    return {"pc": recognize.device_info(), "vehicle": vehicle.status()}


def _key(value):
    plain = unicodedata.normalize("NFKD", value or "").casefold()
    return re.sub("[^a-z0-9]", "", plain)


def _plate(row, items):
    best = recognize.best_plate(items)
    fields = {"plates_json": json.dumps(items, ensure_ascii=False)}
    if not best:
        return fields
    iso, country_conf = recognize.decide_country(best, row["loc_country"])
    if row["plate"] and row["plate"] != best["text"]:
        # Existujúci prepis má prednosť pred ďalším čítaním.
        fields["plate_alt"] = best["text"]
        return fields
    fields["bbox"] = json.dumps(best["bbox"])
    if not row["plate"]:
        fields.update(plate=best["text"], plate_conf=best["conf"], plate_alt=None)
    if not row["plate_country"] and iso:
        fields.update(plate_country=iso, country_conf=round(country_conf, 3))
    return fields


def _compare(row, local, ai, detail):
    """Zachová ručné hodnoty, pri rozpore ponúkne druhú možnosť na kontrolu."""
    fields = {}
    alt = ai.get("plate")
    if alt and not row["plate"]:
        fields.update(plate=alt, plate_conf=0.5)
    elif alt and alt != row["plate"]:
        fields["plate_alt"] = alt
    country = ai.get("country")
    if country in countries.COUNTRIES:
        if not row["plate_country"]:
            fields.update(plate_country=country, country_conf=0.5)
        elif country != row["plate_country"]:
            detail["country_alt"] = country

    choice, source = local, "local"
    if ai.get("make") and ai.get("confidence", 0) >= 0.75:
        # Kratší názov rovnakého radu neprepisuje jeho konkrétny variant.
        less_specific = any(
            _key(candidate.get("make")) == _key(ai["make"]) and
            (candidate.get("model") or "").casefold().startswith((ai.get("model") or "").casefold() + " ")
            for candidate in (row, local)
        )
        if less_specific:
            detail["shorter"] = True
        elif ai.get("model") or not local.get("model"):
            choice, source = ai, "lm"
    make = choice.get("make") or ""
    model = choice.get("model") or ""
    if not make:
        return fields
    if (source == "lm" and model and ai["confidence"] >= 0.9 and row["car_src"] == "local"
            and row["review"] == "pending" and row["upload_status"] == "none"):
        fields.update(make=make, model=model, car_src="lm")
        return fields
    if ((row["make"] and _key(row["make"]) != _key(make)) or
            (row["model"] and model and _key(row["model"]) != _key(model))):
        detail["other"] = f"{make} {model}".strip()
        return fields
    if not row["make"]:
        fields["make"] = make
    if model and not row["model"]:
        fields["model"] = model
    if ("make" in fields or "model" in fields) and row["car_src"] != "manual":
        fields["car_src"] = source
    return fields


def _phase(job, phase, message):
    job.check()
    job.phase, job.message = phase, message
    job.done = job.total = 0


def run(job, mode: str, ids=None, folder="", files=None, recursive=True):
    from . import vehicle
    job.details = {}
    result = job.result
    result.update(mode=mode, processed=0, plates=0, cars=0, ai=0, errors=0, skipped=0, warnings=[])

    def warn(message):
        if message and message not in result["warnings"] and len(result["warnings"]) < 4:
            result["warnings"] = [*result["warnings"], str(message)[:240]]

    if folder or files:
        _phase(job, "scan", "Načítavam fotky a údaje o mieste…")
        ids = scanner.scan(job, folder, recursive, files=files)
        if ids:
            result["first"] = ids[0]
    where = ("review<>'skip' AND upload_status IN ('none','queued','failed') "
             "AND stage<>'new' AND sha256 IS NOT NULL")
    if ids is None:
        # Dávka pokračuje iba v chýbajúcich výsledkoch. AI doplní aj lokálne odhady.
        where += (" AND (stage<>'analyzed' OR COALESCE(plate,'')='' OR COALESCE(plate_country,'')='' "
                  "OR COALESCE(make,'')='' OR COALESCE(model,'')=''"
                  + (" OR car_src='local'" if mode == "ai" else "") + ")")
    elif not ids:
        job.message = "Vo výbere nie sú podporované fotky."
        return
    selected = set(ids) if ids is not None else None
    if selected and len(selected) < 900:
        rows = db.q(f"SELECT * FROM photos WHERE {where} AND id IN ({','.join('?' * len(selected))}) ORDER BY id",
                    list(selected))
    else:
        rows = [r for r in db.q(f"SELECT * FROM photos WHERE {where} ORDER BY id")
                if selected is None or r["id"] in selected]
    if selected is not None:
        result["skipped"] = len(selected) - len(rows)
    if not rows:
        job.message = ("Nie je čo doplniť." if not result["skipped"] else
                       "Vybrané fotky sa nedajú spracovať. Skontrolujte ich stav v knižnici.")
        return
    result["first"] = rows[0]["id"]
    _phase(job, "prepare", "Pripravujem rozpoznávanie v počítači…")
    try:
        recognize.get_alpr(use_gpu=True)
    except Exception as exc:
        raise RuntimeError(f"Nepodarilo sa pripraviť čítanie ŠPZ. {exc}") from exc
    workers = recognize.device_info()["workers"]
    vehicle_ready = vehicle.status()["ready"]
    if not vehicle_ready:
        warn("Lokálny model áut chýba. Rozpoznanie ŠPZ funguje aj bez neho.")
    use_ai = mode == "ai"
    if use_ai:
        _phase(job, "prepare", "Spúšťam obrazový model v LM Studiu…")
        try:
            if not _local_server():
                raise ValueError("V nastaveniach vyberte LM Studio na tomto počítači.")
            server = lmstudio.setup()
            if not server.get("ready"):
                raise ValueError(server.get("message") or server.get("error") or "Chýba obrazový model.")
            result["model"] = server["model"]
        except Exception as exc:
            use_ai = False
            warn(f"Pokračujem bez LM Studia. {exc}")

    _phase(job, "analyze", "Čítam ŠPZ a rozpoznávam vozidlá…")
    job.total = len(rows)
    failures = 0
    for row, loaded, error in recognize._prefetch(rows, min(workers, len(rows))):
        job.check()
        pid = row["id"]
        detail = {}
        job.message = f"Rozpoznávam fotku {job.done + 1} z {job.total}…"
        try:
            if error or loaded is None:
                raise ValueError(error or "Súbor sa nedá načítať.")
            pixels, small = loaded
            fields = _plate(row, recognize.detect_plates(pixels, use_gpu=True))
            current = row | fields
            local, ai = {}, {}
            if vehicle_ready:
                try:
                    local = vehicle.predict(small, json.loads(current["bbox"] or "null"), use_gpu=True) or {}
                    detail["local"] = local
                except Exception as exc:
                    warn(f"Lokálne rozpoznanie auta zlyhalo. {exc}")
            job.check()
            if use_ai:
                job.message = f"AI kontroluje fotku {job.done + 1} z {job.total}…"
                try:
                    ai = lmstudio.analyze(small, current["plate"] or "", bbox=current["bbox"]) or {}
                    if not ai:
                        raise ValueError("Model neposkytol použiteľnú odpoveď.")
                    detail["ai"] = ai
                    result["ai"] += 1
                    failures = 0
                except Exception as exc:
                    failures += 1
                    warn(f"Kontrola cez AI neprešla. {exc}")
                    if failures >= 3:
                        warn("Ďalšie fotky spracujem bez LM Studia.")
                        use_ai = False
            fields.update(_compare(current, local, ai, detail))
            fields.update(stage="analyzed", error=None)
            job.check()
            db.update(pid, **fields)
            job.details[pid] = detail
            current.update(fields)
            result["processed"] += 1
            result["plates"] += int(bool(current["plate"]))
            result["cars"] += int(bool(current["make"] and current["model"]))
        except Cancelled:
            raise
        except Exception as exc:  # Chybná snímka alebo chyba ovládača nemá ukončiť dávku.
            result["errors"] += 1
            detail["error"] = str(exc)
            job.details[pid] = detail
            if row["stage"] != "analyzed":
                db.update(pid, stage="error", error=str(exc))
            warn(str(exc))
        job.step()
    _phase(job, "duplicates", "Kontrolujem duplicity…")
    duplicates.find(job)
    job.phase = "complete"
    job.message = (f"Spracované {result['processed']} · ŠPZ {result['plates']} · vozidlá {result['cars']}"
                   + (f" · kontrola AI {result['ai']}" if mode == "ai" else "")
                   + (f" · chyby {result['errors']}" if result["errors"] else "")
                   + (f" · vynechané {result['skipped']}" if result["skipped"] else ""))
