"""Hľadanie duplicít – iba OZNAČUJE, nikdy nič nemaže."""
from __future__ import annotations

from collections import Counter

import numpy as np

from . import db
from .config import cfg


def mark(check=lambda: None) -> Counter:
    """Označí duplicity v celej knižnici a vráti ich počty podľa druhu. Zapisuje iba zmeny."""
    threshold = int(cfg["duplicates"]["phash_threshold"])
    rows = db.q("""SELECT id, sha256, phash, plate, plate_country, review, dup_of, dup_kind FROM photos
                   WHERE sha256 IS NOT NULL OR dup_of IS NOT NULL
                   ORDER BY upload_status='done' DESC, review='ok' DESC, review='skip', id""")
    found: dict[int, tuple[int, str]] = {}

    first: dict = {}
    for r in rows:
        if r["sha256"] and first.setdefault(r["sha256"], r["id"]) != r["id"]:
            found[r["id"]] = first[r["sha256"]], "exact"

    cand = [r for r in rows if r["sha256"] and r["phash"] and r["id"] not in found]
    if threshold > 0 and cand:
        hashes = np.array([int(r["phash"], 16) for r in cand], dtype=np.uint64)
        taken = np.zeros(len(cand), dtype=bool)
        for i, r in enumerate(cand):
            if i % 200 == 0:
                check()
            if taken[i]:
                continue
            near = np.nonzero(np.bitwise_count(hashes[i + 1:] ^ hashes[i]) <= threshold)[0] + i + 1
            for j in near[~taken[near]]:
                taken[j] = True
                found[cand[j]["id"]] = r["id"], "similar"

    if cfg["duplicates"].get("flag_same_plate", True):
        first = {}
        for r in rows:
            plate = (r["plate"] or "").strip().upper()
            if not plate or not r["sha256"] or r["id"] in found or r["review"] == "skip":
                continue
            other = first.setdefault(((r["plate_country"] or "").upper(), plate), r["id"])
            if other != r["id"]:
                found[r["id"]] = other, "same_plate"

    check()
    changes = [(*found.get(r["id"], (None, None)), r["id"]) for r in rows
               if (r["dup_of"], r["dup_kind"]) != found.get(r["id"], (None, None))]
    if changes:
        with db.conn() as c:
            c.executemany("UPDATE photos SET dup_of=?, dup_kind=? WHERE id=?", changes)
    return Counter(kind for _, kind in found.values())


def find(job) -> None:
    job.message = "Hľadám duplicity…"
    n = mark(job.check)
    job.message = (f"Hotovo: {n['exact']} presných, {n['similar']} podobných, {n['same_plate']} s rovnakou ŠPZ. "
                   "Originály ostali nedotknuté.")
