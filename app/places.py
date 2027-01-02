"""Vyhľadávanie miest bez internetu. Používa rovnaké údaje ako určenie miesta podľa GPS."""
from __future__ import annotations

import re
from collections import Counter
from functools import lru_cache
from pathlib import Path

from . import countries, db
from .countries import _plain

# Slovenské názvy miest, ktoré databáza GeoNames vedie v inom jazyku.
EXONYMS = {
    "Viedeň": "Vienna", "Praha": "Prague", "Budapešť": "Budapest", "Krakov": "Kraków", "Varšava": "Warsaw",
    "Mníchov": "Munich", "Drážďany": "Dresden", "Lipsko": "Leipzig", "Norimberg": "Nuremberg", "Štrasburg": "Strasbourg",
    "Rím": "Rome", "Miláno": "Milan", "Benátky": "Venice", "Janov": "Genoa", "Terst": "Trieste", "Florencia": "Florence",
    "Paríž": "Paris", "Londýn": "London", "Brusel": "Brussels", "Kodaň": "Copenhagen", "Štokholm": "Stockholm",
    "Ženeva": "Genève", "Záhreb": "Zagreb", "Ľubľana": "Ljubljana", "Belehrad": "Belgrade", "Bukurešť": "Bucharest",
    "Kyjev": "Kyiv", "Užhorod": "Uzhhorod", "Ľvov": "Lviv", "Atény": "Athens", "Lisabon": "Lisbon", "Ostrihom": "Esztergom",
    "Ráb": "Győr", "Štajerský Hradec": "Graz", "Nový Jork": "New York City", "New York": "New York City",
    "Dubaj": "Dubai", "Abú Zabí": "Abu Dhabi", "Vídeň": "Vienna", "Mnichov": "Munich", "Norimberk": "Nuremberg", "Istanbul": "Istanbul",
}


@lru_cache(maxsize=1)
def _index() -> list[tuple[str, int, dict]]:
    from reverse_geocode import GeocodeData

    rows = [(_plain(place["city"]), place.get("population") or 0, place) for place in GeocodeData()._locations]
    rows.sort(key=lambda r: -r[1])
    return rows


def _entry(place: dict) -> dict:
    code = (place.get("country_code") or "").upper()
    return {"place": place["city"], "region": place.get("state") or "", "loc_country": code,
            "country_name": countries.name_sk(code) or code, "lat": place["latitude"], "lon": place["longitude"]}


@lru_cache(maxsize=1)
def _names() -> dict[str, list[dict]]:
    names: dict[str, list[dict]] = {}
    for name, _, place in _index():
        names.setdefault(name, []).append(place)
    return names


def _exact(text: str, country: str = "") -> dict | None:
    query = _plain(text)
    names = dict.fromkeys([query, *(_plain(city) for name, city in EXONYMS.items() if _plain(name) == query)])
    found = [place for name in names if name for place in _names().get(name, [])]
    near = country, countries.region_to_iso(text)  # San Marino je skôr štát než predmestie Los Angeles.
    return next((p for code in near for p in found if code and p.get("country_code") == code), found[0] if found else None)


def exact(text: str, country: str = "") -> dict | None:
    """Miesto s presne takým názvom. Domáca krajina a väčšie mesto majú prednosť."""
    found = _exact(text, country)
    return _entry(found) if found else None


def warm() -> None:
    """Načíta databázu miest vopred, aby prvé hľadanie nečakalo."""
    _names()


def search(text: str, country: str = "", limit: int = 8) -> list[dict]:
    """Mestá a obce začínajúce sa zadaným textom. Domáca krajina má prednosť, potom počet obyvateľov."""
    query = _plain(text.split(",")[0])
    if len(query) < 2:
        return []
    foreign = {_plain(city) for name, city in EXONYMS.items() if _plain(name).startswith(query)}
    near, far = [], []
    for name, _, place in _index():
        if name.startswith(query) or name in foreign:
            (near if place.get("country_code") == country else far).append((name != query and name not in foreign, place))
    # Presná zhoda patrí pred dlhší názov, ak ide o rovnakú krajinu.
    near.sort(key=lambda r: r[0])
    far.sort(key=lambda r: r[0])
    return [_entry(place) for _, place in (near + far)[:limit]]


# ---------- jedno miesto pre viac fotiek ----------
# Fotoaparát bez GPS miesto neuloží. Používateľ ho zadá raz pre priečinok alebo deň.
MISSING = ("""COALESCE(place,'')='' AND lat IS NULL AND review<>'skip' AND stage IN ('scanned','analyzed')
              AND upload_status IN ('none','queued','failed','skipped') AND COALESCE(dismissed,'') NOT LIKE '%"place"%'""")
COLUMNS = ("place", "region", "loc_country", "lat", "lon", "gps_src")
# Bežné slová z názvov priečinkov, ktoré sú zároveň názvami obcí.
_WORDS = {"best", "most", "nove", "novy", "nova", "stare", "cars", "auto", "foto", "photos", "plates", "pictures", "documents",
          "canon", "sony", "mobile", "album", "img", "new", "old", "all", "rest", "original", "backup", "desktop",
          "summer", "winter", "leto", "zima", "jar", "maj", "marec", "april", "august", "may", "march", "june", "july"}


def guess(folder: str, country: str = "") -> dict | None:
    """Návrh podľa názvu priečinka, napr. „2026-05 Viedeň“. Používateľ ho potvrdí alebo prepíše."""
    path = Path(folder)
    for name in (path.name, path.parent.name):
        words = re.findall(r"[^\W\d_]{2,}", name)
        for size in range(min(4, len(words)), 0, -1):
            for i in range(len(words) - size + 1):
                text = " ".join(words[i:i + size])
                if size == 1 and (len(text) < 3 or _plain(text) in _WORDS):
                    continue
                found = _exact(text, country)
                # Malá obec v cudzine je skôr náhodná zhoda jedného slova.
                if found and (size > 1 or found.get("country_code") == country or (found.get("population") or 0) >= 20000):
                    return _entry(found)
    return None


def _folder(row: dict) -> str:
    return str(Path(row["src_path"]).parent)


def _day(row: dict) -> str:
    return (row["taken_at"] or "")[:10] if row["date_src"] in ("exif", "manual") else ""


def _usual(key) -> dict[str, dict]:
    """Miesto, ktoré v priečinku alebo dni prevažuje na fotkách so známym miestom."""
    seen: dict[str, Counter] = {}
    for r in db.q("SELECT src_path, taken_at, date_src, place, region, loc_country, lat, lon FROM photos WHERE place<>''"):
        seen.setdefault(key(r), Counter())[tuple(r[k] for k in COLUMNS[:5])] += 1
    out = {}
    for name, found in seen.items():
        place, n = found.most_common(1)[0]
        if name and n >= .6 * found.total():
            out[name] = dict(zip(COLUMNS, place))
    return out


def groups(by: str = "", country: str = "") -> dict:
    """Fotky bez miesta rozdelené podľa dňa alebo priečinka, každá skupina s návrhom a ukážkami."""
    rows = db.q(f"SELECT id, src_path, taken_at, date_src FROM photos WHERE {MISSING} ORDER BY taken_at, id")
    keys = {"folder": _folder, "day": _day}
    split = {}
    for name, key in keys.items():
        split[name] = {}
        for r in rows:
            split[name].setdefault(key(r), []).append(r)
    if by not in keys:
        # Priečinky pomôžu, ak ich je viac a nie sú drobnejšie než dni.
        by = "folder" if 1 < len(split["folder"]) <= max(2, len(split["day"])) else "day"
    usual = _usual(keys[by]) if rows else {}
    out = []
    for key, found in split[by].items():
        folders = {_folder(r) for r in found}
        days = sorted({d for r in found if (d := _day(r))})
        where = usual.get(key) or (guess(folders.pop(), country) if len(folders) == 1 else None)
        step = max(1, (len(found) - 1) // 2)
        out.append({"key": key, "count": len(found), "from": days[0] if days else "", "to": days[-1] if days else "",
                    "samples": [r["id"] for r in found[::step][:3]],
                    "place": {k: where[k] for k in COLUMNS[:5]} if where else None})
    return {"by": by, "total": len(rows), "groups": out}


def fill(by: str, choices: dict[str, dict]) -> int:
    """Doplní miesto fotkám, ktoré ho nemajú. Pri priečinkoch má prednosť najbližší nadradený."""
    changes = []
    for r in db.q(f"SELECT id, src_path, taken_at, date_src FROM photos WHERE {MISSING}"):
        if by == "day":
            found = choices.get(_day(r))
        else:
            found = next((choices[str(p)] for p in Path(r["src_path"]).parents if str(p) in choices), None)
        if found:
            changes.append((*(found.get(k) for k in COLUMNS), db.now(), r["id"]))
    if changes:
        with db.conn() as c:
            c.executemany(f"UPDATE photos SET {', '.join(f'{k}=?' for k in COLUMNS)}, updated_at=? WHERE id=?", changes)
    return len(changes)
