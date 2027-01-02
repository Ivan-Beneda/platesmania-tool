"""Spracovanie fotiek: ŠPZ, krajina, auto, obsah fotky a duplicity. Voliteľne aj nahrávanie vybraného priečinka."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlsplit

from . import countries, db, duplicates, lmstudio, photo, places, plates, recognize, renamer, rules, scanner
from .config import cfg
from .confidence import review_reason
from .jobs import Cancelled
from .uploader import uploader
from .vehicle import key as _key
from .vehicle import known as _known

UNSENT = "review<>'skip' AND upload_status IN ('none','queued','failed')"
OPEN = f"{UNSENT} AND stage<>'new' AND sha256 IS NOT NULL"
INCOMPLETE = ("(stage<>'analyzed' OR COALESCE(plate,'')='' OR COALESCE(plate_country,'')='' "
              "OR COALESCE(make,'')='' OR COALESCE(model,'')='')")


def _local_server() -> bool:
    url = urlsplit(cfg["lmstudio"]["url"])
    return url.scheme in ("http", "https") and url.hostname in ("localhost", "127.0.0.1", "::1")


def hardware():
    from . import vehicle
    return {"pc": recognize.device_info(), "vehicle": vehicle.status()}


def _settled(row) -> bool:
    """Údaje, ktoré používateľ potvrdil schválením, sa samy nemenia."""
    return row["review"] == "ok"


def _plate(row, items, refresh=False):
    best = recognize.best_plate(items)
    fields = {"plates_json": json.dumps(items, ensure_ascii=False)}
    if not best:
        return fields
    found = recognize.interpret(best, row["loc_country"])
    manual = _settled(row) or row.get("plate_src") == "manual" or (row["plate"] and row["plate_conf"] == 1)
    keep = bool(row["plate"]) and (manual or not refresh)
    if keep and row["plate"] != found["plate"]:
        # Existujúci prepis má prednosť pred ďalším čítaním.
        if not _settled(row) or not row["plate_alt"]:
            fields["plate_alt"] = found["plate"]
        return fields
    fields.update(bbox=found["bbox"], plate_rows=found["plate_rows"])
    if not keep:
        fields.update(plate=found["plate"], plate_conf=found["plate_conf"], plate_alt=found["plate_alt"])
    country_manual = _settled(row) or row["country_conf"] == 1
    if found["plate_country"] and (not row["plate_country"] or (refresh and not country_manual)):
        fields.update(plate_country=found["plate_country"], country_conf=found["country_conf"])
    return fields


def _same(a, b) -> bool:
    return _key(a.get("make")) == _key(b.get("make")) and _key(a.get("model")) == _key(b.get("model"))


def _vehicle(local, ai) -> dict:
    """Spojí dva nezávislé odhady.

    Istota, ktorú si jazykový model priradí sám, nie je meraním. Pri rozpore preto nikdy neprepíše lokálny výsledok.
    """
    options = [a for a in local.get("alternatives") or [] if a.get("make") and a.get("model")]

    def result(car, source="local", others=(), conflict=False, shorter=False):
        return {"car": car, "source": source, "others": list(others), "conflict": conflict, "shorter": shorter}

    unsure = [] if local.get("model") else options
    if not ai.get("make") or ai.get("confidence", 0) < .75:
        return result(local, others=unsure)
    if not local.get("make"):
        return result(ai, "lm", [o for o in options if not _same(o, ai)])
    if _key(local["make"]) != _key(ai["make"]):
        return result(local, others=[ai], conflict=True)
    if not ai.get("model"):
        return result(local, others=unsure)
    if local.get("model"):
        if _same(local, ai):
            return result(local)
        if local["model"].casefold().startswith(ai["model"].casefold() + " "):
            return result(local, shorter=True)
        if ai["model"].casefold().startswith(local["model"].casefold() + " ") and not _known(ai["make"], ai["model"]):
            return result(ai, "lm")
        return result(local, others=[ai], conflict=True)
    support = next((a["confidence"] for a in options[:2] if _same(a, ai)), 0)
    if support >= .2 or not _known(ai["make"], ai["model"]):
        return result(ai, "lm", [o for o in options if not _same(o, ai)])
    # Katalóg model pozná a na fotke ho nevidí. Rozhodne používateľ.
    return result({"make": local["make"], "model": ""}, others=[*options[:1], ai, *options[1:]], conflict=True)


def _compare(row, local, ai, detail, refresh=False):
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
    if ai.get("region") and not row.get("plate_region") and \
            fields.get("plate_country", row["plate_country"]) in plates.REGIONAL:
        fields["plate_region"] = ai["region"]

    found = _vehicle(local, ai)
    others, conflict = found["others"], found["conflict"]
    if found["shorter"]:
        detail["shorter"] = True
    make, model = found["car"].get("make") or "", found["car"].get("model") or ""
    manual = _settled(row) or row["car_src"] == "manual"
    if manual or not refresh:
        current = {"make": row["make"] or "", "model": row["model"] or ""}
        if make and ((current["make"] and _key(current["make"]) != _key(make)) or
                     (current["model"] and model and _key(current["model"]) != _key(model))):
            others, conflict = [{"make": make, "model": model}, *others], True
            make, model = "", ""
        others = [o for o in others if not _same(o, current)]
        if make and not current["make"]:
            fields["make"] = make
        if model and not current["model"]:
            fields["model"] = model
        if ("make" in fields or "model" in fields) and not manual:
            fields["car_src"] = found["source"]
    elif make:
        fields.update(make=make, model=model, car_src=found["source"])
    clean = []
    for o in others:
        item = {"make": o["make"], "model": o.get("model") or ""}
        if item not in clean and not (fields.get("make", row["make"]) == item["make"]
                                      and fields.get("model", row["model"]) == item["model"]):
            clean.append(item)
    if clean and conflict:
        detail["other"] = f"{clean[0]['make']} {clean[0]['model']}".strip()
    fields["car_alt"] = json.dumps(clean[:3], ensure_ascii=False) if clean else None
    return fields


def _twin(row) -> dict:
    """Údaje o aute z inej fotky rovnakej ŠPZ, ktorú používateľ už schválil."""
    if not row["plate"] or not row["plate_country"] or row["car_src"] == "manual" or _settled(row):
        return {}
    return db.q1("""SELECT make, model, generation, plate_type, plate_region FROM photos
                    WHERE id<>? AND plate=? AND plate_country=? AND review='ok' AND COALESCE(make,'')<>''
                    ORDER BY upload_status='done' DESC, id DESC LIMIT 1""",
                 (row["id"], row["plate"], row["plate_country"])) or {}


def _settle(job, ids, mode, sure):
    """Priebežne označí duplicity a fotky, pri ktorých nie je čo overovať, pripraví na nahratie.

    Pri tisícoch fotiek sa tak dá kontrolovať aj nahrávať, kým sa ostatné ešte čítajú.
    """
    if not ids:
        return
    duplicates.mark()
    approved = []
    for pid in ids if sure and cfg["automation"]["auto_approve"] else []:
        row = db.get(pid)
        if row and not review_reason(row, job.details.get(pid, {}), mode):
            db.update(pid, review="ok", upload_status="queued", upload_error=None)
            approved.append(pid)
    job.result["approved"] = job.result.get("approved", 0) + len(approved)
    renamer.approved(approved)
    for pid in ids:
        job.details.get(pid, {}).pop("items", None)


def _phase(job, phase, message):
    job.check()
    job.phase, job.message = phase, message
    job.done = job.total = 0


def _publish(job, ids, mode):
    """Rozhodni o celej dávke po vyhodnotení duplicít. Odovzdaj len schválené snímky."""
    _phase(job, "approval", "Kontrolujem spoľahlivosť rozpoznania…")
    job.total = len(ids)
    batch = []
    review = []
    c = db.conn()
    with c:
        # Zamkni zápis medzi poslednou kontrolou stavu a vytvorením zoznamu na odoslanie.
        c.execute("BEGIN IMMEDIATE")
        for pid in ids:
            job.check()
            row = db.get(pid)
            detail = job.details.get(pid, {})
            if row and row["review"] == "pending" and row["upload_status"] == "none":
                reason = review_reason(row, detail, mode)
                if reason:
                    db.update(pid, commit=False, upload_error=reason)
                    review.append(pid)
                else:
                    db.update(pid, commit=False, review="ok", upload_status="queued", upload_error=db.BATCH_MARKER)
                    batch.append(db.get(pid))
            job.step()
        job.check()
    job.result.update(approved=len(batch), review=len(review), skipped=len(ids)-len(batch)-len(review))
    if review:
        job.result["first"] = review[0]
    if batch:
        try:
            job.check()
            if not uploader.command("batch", batch_rows=batch):
                raise RuntimeError("Nahrávanie sa nespustilo. Skontrolujte stav prehliadača a skúste znova.")
        except Exception:
            with c:
                c.executemany("""UPDATE photos SET review='pending',upload_status='none',
                                upload_error='Nahrávanie sa nespustilo. Skúste znova.'
                                WHERE id=? AND upload_status='queued' AND upload_error=?""",
                              [(r["id"], db.BATCH_MARKER) for r in batch])
            job.result.update(approved=0, review=len(review)+len(batch))
            raise
    job.phase = "complete"
    job.message = (f"Schválené na nahrávanie {len(batch)} · na kontrolu {len(review)}"
                   f" · vynechané {job.result['skipped']}")


def select(scope: str) -> list[int]:
    """Fotky na samostatné rozpoznanie z knižnice. new dokončí aj pridávanie, ktoré sa prerušilo."""
    where = {"new": f"{UNSENT} AND stage IN ('new','scanned','error')", "all": f"{OPEN} AND review='pending'",
             "missing": f"{OPEN} AND {INCOMPLETE}"}[scope]
    return [r["id"] for r in db.q(f"SELECT id FROM photos WHERE {where} ORDER BY id")]


def run(job, mode: str, ids=None, folder="", files=None, recursive=True, publish=False, refresh=False, sure=False,
        where=None):
    """sure pripraví nové isté fotky na nahratie, publish ich aj hneď odošle. where je miesto pre fotky bez GPS."""
    from . import vehicle
    job.details = {}
    result = job.result
    result.update(mode=mode, processed=0, plates=0, cars=0, ai=0, errors=0, skipped=0, warnings=[])
    if publish:
        if not folder or files is not None or ids is not None:
            raise ValueError("Na automatické nahrávanie vyberte priečinok.")
        result.update(publish=True, approved=0, review=0)

    def warn(message):
        if message and message not in result["warnings"] and len(result["warnings"]) < 4:
            result["warnings"] = [*result["warnings"], str(message)[:240]]

    if folder or files:
        _phase(job, "scan", "Načítavam fotky a údaje o mieste…")
        if publish:
            root = Path(folder).resolve()
            # Neodosielaj súbory mimo vybraného priečinka cez odkazy ani interné miniatúry.
            files = [p for p in scanner.list_images(folder, recursive)
                     if (resolved := Path(p).resolve()).is_relative_to(root)
                     and not any(resolved.is_relative_to(d) for d in scanner.internal()) and not Path(p).is_symlink()]
        try:
            ids = scanner.scan(job, folder, recursive, files=files)
        finally:
            if where:
                places.fill("folder", where)
        if ids:
            result["first"] = ids[0]
    elif ids:
        # Súbory, ktoré sa naposledy nestihli alebo nedali otvoriť, načítaj znova.
        wanted = set(ids)
        unread = [r["src_path"] for r in db.q("SELECT id, src_path FROM photos WHERE sha256 IS NULL") if r["id"] in wanted]
        if unread:
            _phase(job, "scan", "Načítavam fotky…")
            scanner.scan(job, "", files=unread)
    added = bool(folder or files)
    if not ids:
        job.message = "Vo výbere nie sú podporované fotky." if added else "Nie je čo rozpoznávať."
        return
    rule = OPEN
    if publish:
        rule += " AND review='pending' AND upload_status='none'"
    elif added:
        rule += " AND stage<>'analyzed'"  # Fotky, ktoré už v knižnici sú, netreba čítať znova.
    selected = set(ids)
    rows = [r for r in db.q(f"SELECT id, src_path FROM photos WHERE {rule} ORDER BY id") if r["id"] in selected]
    result["skipped"] = len(selected) - len(rows)
    if not rows:
        if publish:
            _publish(job, ids, mode)
            return
        job.message = ("Tieto fotky sa nedajú otvoriť alebo ich už v knižnici máte." if added else
                       "Vybrané fotky sa nedajú spracovať. Skontrolujte ich stav v knižnici.")
        return
    result["first"] = rows[0]["id"]
    job.pending = {r["id"] for r in rows}
    _phase(job, "prepare", "Pripravujem rozpoznávanie v počítači…")
    use_gpu = cfg["recognition"]["use_gpu"]
    try:
        recognize.get_alpr(use_gpu=use_gpu)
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

    failures = 0

    def analyze(row, loaded, error):
        nonlocal use_ai, failures
        pid, detail = row["id"], {}
        job.details[pid] = detail
        job.message = f"Rozpoznávam fotku {job.done + 1} z {job.total}…"
        try:
            if error or loaded is None:
                raise ValueError(error or "Súbor sa nedá načítať.")
            pixels, small = loaded
            photo.save_thumb(pid, small)
            items = recognize.detect_plates(pixels, use_gpu=use_gpu)
            fields = _plate(row, items, refresh)
            if publish or sure:
                detail["items"] = items
            current = row | fields
            box = json.loads(current["bbox"] or "null")
            fields.update(rules.inspect(pixels, row, box, current.get("plate_rows") or 1))
            local, ai = {}, {}
            if vehicle_ready:
                try:
                    local = vehicle.predict(small, box, use_gpu=use_gpu) or {}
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
            fields.update(_compare(current, local, ai, detail, refresh))
            twin = _twin(current | fields)
            if twin:
                other = local if local.get("model") and not _same(local, twin) else None
                fields.update(make=twin["make"], model=twin["model"], car_src="same",
                              car_alt=json.dumps([{k: other[k] for k in ("make", "model")}], ensure_ascii=False) if other else None)
                fields.update({k: twin[k] for k in ("generation", "plate_type", "plate_region") if twin[k] and not current[k]})
            fields.update(stage="analyzed", error=None)
            job.check()
            db.update(pid, **fields)
            current.update(fields)
            result["processed"] += 1
            result["plates"] += int(bool(current["plate"]))
            result["cars"] += int(bool(current["make"] and current["model"]))
        except Cancelled:
            raise
        except Exception as exc:  # Chybná snímka alebo chyba ovládača nemá ukončiť dávku.
            result["errors"] += 1
            detail["error"] = str(exc)
            if row["stage"] != "analyzed":
                db.update(pid, stage="error", error=str(exc))
            warn(str(exc))

    _phase(job, "analyze", "Čítam ŠPZ a rozpoznávam vozidlá…")
    job.total = len(rows)
    portion = max(40, len(rows) // 100)
    finished: list[int] = []  # prečítané fotky, ktoré ešte čakajú na posúdenie
    try:
        for row, loaded, error in recognize._prefetch(rows, min(workers, len(rows))):
            job.check()
            pid = row["id"]
            row = db.get(pid)  # Údaje mohol používateľ doplniť tesne pred začiatkom alebo fotku začal nahrávať.
            if row and row["upload_status"] in ("none", "queued", "failed"):
                analyze(row, loaded, error)
                finished.append(pid)
            job.pending.discard(pid)
            if len(finished) >= portion and not publish:
                _settle(job, finished, mode, sure)
                finished = []
            job.step()
    except Cancelled:
        if not publish:
            _settle(job, finished, mode, sure)  # Zastavenie nezahodí, čo je už hotové.
        raise
    if publish:
        _phase(job, "duplicates", "Kontrolujem duplicity…")
        duplicates.mark(job.check)
        _publish(job, ids, mode)
        return
    _settle(job, finished, mode, sure)
    job.phase = "complete"
    approved = result.get("approved", 0)
    job.message = (f"Rozpoznané {result['processed']}"
                   + (f" · pripravené na nahratie {approved}" if approved else "")
                   + (f" · na kontrolu {result['processed'] - approved}" if result["processed"] > approved else "")
                   + (f" · chyby {result['errors']}" if result["errors"] else "")
                   + (f" · {'už v knižnici' if added else 'vynechané'} {result['skipped']}" if result["skipped"] else ""))
