"""Čo sa nástroj naučil z fotiek, ktoré používateľ sám odoslal alebo potvrdil.

Ukladajú sa iba voľby vo formulári a podoba stránky po odoslaní. Údaje zostávajú v miestnej databáze
a dajú sa zmazať v Nastaveniach.
"""
from __future__ import annotations

import json
import re
from urllib.parse import parse_qsl, urlsplit

from . import countries, db, plates, rules
from .vehicle import key as name_key

KINDS = {"success": "Podoba stránky po nahratí", "gallery": "Adresa galérie", "type": "Typ značky",
         "look": "Vzhľad tabuľky", "make": "Názov výrobcu", "model": "Názov modelu", "trusted": "Overené vypĺňanie krajiny"}


def remember(kind: str, key: str, value: str) -> None:
    if kind in KINDS and key and value:
        db.x("""INSERT INTO learned(kind, key, value, uses, updated_at) VALUES(?,?,?,1,?)
                ON CONFLICT(kind, key, value) DO UPDATE SET uses=uses+1, updated_at=excluded.updated_at""",
             (kind, key, value, db.now()))


def best(kind: str, key: str, share: float = .6) -> str | None:
    """Prevažujúca hodnota. Pri nejednotných voľbách radšej nič."""
    rows = db.q("SELECT value, uses FROM learned WHERE kind=? AND key=? ORDER BY uses DESC, updated_at DESC", (kind, key))
    if not rows or rows[0]["uses"] < share * sum(r["uses"] for r in rows):
        return None
    return rows[0]["value"]


def known(kind: str, key: str) -> list[str]:
    return [r["value"] for r in db.q("SELECT value FROM learned WHERE kind=? AND key=?", (kind, key))]


def forget(kind: str | None = None, key: str | None = None) -> int:
    if kind and key:
        return db.x("DELETE FROM learned WHERE kind=? AND key=?", (kind, key))
    return db.x("DELETE FROM learned WHERE kind=?", (kind,)) if kind else db.x("DELETE FROM learned")


def overview() -> list[dict]:
    """Zoznam pre Nastavenia so zrozumiteľným popisom namiesto vnútorných kľúčov."""
    rows = db.q("SELECT kind, key, value, uses, updated_at FROM learned ORDER BY kind, key, uses DESC")
    return [dict(r, label=KINDS.get(r["kind"], r["kind"]), text=_describe(r["kind"], r["key"], r["value"])) for r in rows]


def _describe(kind: str, key: str, value: str) -> str:
    parts = key.split("|")
    place = countries.name_sk(parts[0]) or parts[0]
    if kind == "success":
        return value.split(" | ")[-1]
    if kind == "gallery":
        return f"{countries.name_sk(parts[-1]) or parts[-1]} → {value}"
    if kind == "trusted":
        return place
    if kind in ("type", "look"):
        name = plates.KINDS.get(parts[1], parts[1]).lower()
        extra = plates.example(parts[2]) if kind == "type" else "dva riadky" if parts[2] == "2" else "jeden riadok"
        return f"{place}, {name}, {extra} → {value}"
    return f"{' '.join(parts)} → {value}"


# ---------- podoba stránky po odoslaní ----------
def _path(url: str) -> str:
    """Adresa bez čísiel a krajiny, aby jedna skúsenosť platila pre všetky galérie."""
    path = re.sub(r"\d+", "#", urlsplit(url).path.rstrip("/") or "/")
    return re.sub(r"^/[a-z]{2}(?=/|$)", "/*", path, flags=re.I)


def _words(text: str, plate: str = "") -> str:
    """Hlásenie bez konkrétnych údajov fotky."""
    kept = [w for w in re.split(r"[^\w]+", (text or "").casefold()) if w and not re.search(r"\d", w)]
    letters = [p for p in re.findall(r"[A-Z]+", plates.normalize(plate)) if p]
    return " ".join(w for w in kept if w.upper() not in letters)[:120]


def landing_key(landing: dict | None, form_url: str, plate: str = "") -> str | None:
    """Podpis stránky po odoslaní. None, ak sa nedá odlíšiť od prázdneho formulára."""
    if not landing or not landing.get("url"):
        return None
    path = _path(landing["url"])
    query = ",".join(sorted({k for k, _ in parse_qsl(urlsplit(landing["url"]).query, keep_blank_values=True)}))
    if path == _path(form_url) and not query:
        notice = next((w for w in (_words(a, plate) for a in landing.get("alerts") or []) if len(w) > 4), "")
        return f"{path} | {notice}" if notice else None
    return path + (f"?{query}" if query else "")


def is_success(landing: dict, form_url: str, origin: str, plate: str = "") -> bool:
    key = landing_key(landing, form_url, plate)
    return bool(key and key in known("success", origin))


def learn_success(row: dict) -> str | None:
    """Zapamätá si stránku po odoslaní fotky, ktorej nahratie používateľ potvrdil."""
    landing = rules._json(row.get("landing"))
    if not isinstance(landing, dict):
        return None
    key = landing_key(landing, landing.get("form") or "", row.get("plate") or "")
    if key and landing.get("origin"):
        remember("success", landing["origin"], key)
    return key


# ---------- voľby vo formulári ----------
def _series(row: dict) -> str:
    code = plates.normalize(row.get("plate"))[:1]
    return "2023" if row.get("plate_country") == "SK" and code == "A" else ""


def type_key(row: dict) -> str:
    return f"{row.get('plate_country')}|{rules.plate_kind(row)}|{plates.signature(row.get('plate'))}"


def look_key(row: dict) -> str:
    return f"{row.get('plate_country')}|{rules.plate_kind(row)}|{row.get('plate_rows') or 1}|{_series(row)}"


def learn_form(row: dict, form: dict | None) -> dict:
    """Uloží voľby z odoslaného formulára. Vráti údaje, ktoré používateľ na webe opravil."""
    if not form:
        return {}
    country, changes = row.get("plate_country") or "", {}
    sent = plates.normalize("".join(p.get("text") or "" for p in form.get("plate") or []))
    same_plate = sent == plates.normalize(row.get("plate"))
    if same_plate:
        if (form.get("type") or {}).get("label"):
            remember("type", type_key(row), form["type"]["label"])
        if (form.get("look") or {}).get("label"):
            remember("look", look_key(row), form["look"]["label"])
        remember("trusted", country, "ok")
    elif 3 <= len(sent) <= 12 and plates.signature(sent) != "":
        changes["plate"] = sent
    make, model = (form.get("make") or {}).get("label") or "", (form.get("model") or {}).get("label") or ""
    if make and row.get("make") and name_key(make) != name_key(row["make"]) and row.get("model") and model \
            and not _alike(row["model"], model):
        changes.update(make=make, model=model)  # Používateľ na webe vybral iné auto.
    elif make:
        # Zapamätaný názov sa použije, iba ak ponuka neobsahuje presnú zhodu. Zhodné názvy netreba ukladať.
        if not row.get("make"):
            changes["make"] = make
        elif name_key(make) != name_key(row["make"]):
            remember("make", name_key(row["make"]), make)
        if model and not row.get("model"):
            changes["model"] = model
        elif model and name_key(model) != name_key(row["model"]):
            remember("model", f"{name_key(row.get('make') or make)}|{name_key(row['model'])}", model)
            if not _alike(row["model"], model):
                changes["model"] = model
    generation = (form.get("generation") or {}).get("label")
    if generation and generation != row.get("generation"):
        changes["generation"] = generation
    if form.get("tags") is not None and set(form["tags"]) != set(rules._json(row.get("tags")) or []):
        changes["tags"] = json.dumps(form["tags"], ensure_ascii=False) if form["tags"] else None
    return changes


def _alike(a: str, b: str) -> bool:
    """Rovnaký model pod iným názvom, napr. E-Class a E-Klasse."""
    from .pmform import model_names
    return name_key(b) in {name_key(n) for n in model_names("", a)}
