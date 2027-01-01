"""Hodnoty fotky pre šablóny (názov súboru, popis, vyplnenie formulára)."""
from __future__ import annotations

import re

from . import countries
from .config import cfg


class _Safe(dict):
    def __missing__(self, key):
        return ""


def render(template: str, values: dict) -> str:
    try:
        out = (template or "").format_map(_Safe(values))
    except (ValueError, IndexError):
        out = template or ""
    out = re.sub(r"\s+", " ", out).strip()
    out = re.sub(r"\s+([,.)])", r"\1", out)
    out = out.replace("()", "").replace(" ,", ",")
    out = re.sub(r"^[\s,.;:–-]+", "", out)
    return re.sub(r"\s+", " ", out).strip()


def photo_values(row: dict) -> dict:
    taken = row.get("taken_at") or ""
    date = taken[:10]
    time = taken[11:19] if len(taken) >= 19 else ""
    y, m, d = (date.split("-") + ["", "", ""])[:3] if date else ("", "", "")
    cc = (row.get("plate_country") or "").upper()
    place = row.get("place") or ""
    v = {
        "id": row.get("id", ""),
        "plate": row.get("plate") or "",
        "country": cc,
        "country_lower": cc.lower(),
        "country_pm": countries.pm_code(cc),
        "country_name": countries.name_en(cc),
        "country_name_sk": countries.name_sk(cc),
        "make": row.get("make") or "",
        "model": row.get("model") or "",
        "date": date,
        "date_src": row.get("date_src") or "",
        "date_dmy": f"{d}.{m}.{y}" if date else "",
        "date_ym": f"{y}-{m}" if date else "",
        "year": y, "month": m, "day": d,
        "time": time,
        "time_compact": time.replace(":", ""),
        "place": place,
        "region": row.get("region") or "",
        "loc_country": row.get("loc_country") or "",
        "loc_country_name": countries.name_en(row.get("loc_country")),
        "place_part": f", {place}" if place else "",
        "lat": "" if row.get("lat") is None else f"{row['lat']:.6f}",
        "lon": "" if row.get("lon") is None else f"{row['lon']:.6f}",
        "file": row.get("file", ""),
    }
    v["description"] = row.get("description") or render(cfg["description_template"], v)
    return v
