"""Hľadanie duplicít – iba OZNAČUJE, nikdy nič nemaže."""
from __future__ import annotations

import numpy as np

from . import db
from .config import cfg


def find(job) -> None:
    thr = int(cfg["duplicates"]["phash_threshold"])
    c = db.conn()
    rows = db.q("""SELECT id, sha256, phash, plate, plate_country, review FROM photos
                   WHERE sha256 IS NOT NULL
                   ORDER BY upload_status='done' DESC, review='ok' DESC, review='skip', id""")
    job.total = len(rows)
    job.message = "Hľadám presné duplicity…"
    root: dict[int, int] = {}
    kind: dict[int, str] = {}

    first_by_sha: dict[str, int] = {}
    for r in rows:
        o = first_by_sha.get(r["sha256"])
        if o is None:
            first_by_sha[r["sha256"]] = r["id"]
        else:
            root[r["id"]] = o
            kind[r["id"]] = "exact"

    job.message = "Hľadám podobné fotky (perceptuálny hash)…"
    cand = [r for r in rows if r["id"] not in root and r["phash"]]
    if thr > 0 and cand:
        ids = np.array([r["id"] for r in cand], dtype=np.int64)
        hashes = np.array([int(r["phash"], 16) for r in cand], dtype=np.uint64)
        taken = np.zeros(len(cand), dtype=bool)
        for i in range(len(cand)):
            if i % 200 == 0:
                job.done = i
                job.check()
            if taken[i]:
                continue
            d = np.bitwise_count(hashes[i + 1:] ^ hashes[i])
            hit = np.nonzero((d <= thr) & ~taken[i + 1:])[0] + i + 1
            for j in hit:
                taken[j] = True
                root[int(ids[j])] = int(ids[i])
                kind[int(ids[j])] = "similar"

    if cfg["duplicates"].get("flag_same_plate", True):
        job.message = "Hľadám rovnaké ŠPZ na viacerých fotkách…"
        first_plate: dict[tuple[str, str], int] = {}
        for r in rows:
            p = (r["plate"] or "").strip()
            if not p or r["id"] in root or r["review"] == "skip":
                continue
            key = ((r["plate_country"] or "").upper(), p.upper())
            o = first_plate.get(key)
            if o is None:
                first_plate[key] = r["id"]
            else:
                root[r["id"]] = o
                kind[r["id"]] = "same_plate"

    job.check()
    # Až hotový výsledok nahradí predošlé označenia, v jedinej transakcii.
    with c:
        c.execute("UPDATE photos SET dup_of=NULL, dup_kind=NULL WHERE dup_of IS NOT NULL OR dup_kind IS NOT NULL")
        c.executemany("UPDATE photos SET dup_of=?, dup_kind=? WHERE id=?",
                      [(o, kind[i], i) for i, o in root.items()])
    job.done = job.total
    n_exact = sum(1 for k in kind.values() if k == "exact")
    n_sim = sum(1 for k in kind.values() if k == "similar")
    n_pl = sum(1 for k in kind.values() if k == "same_plate")
    job.message = f"Hotovo: {n_exact} presných, {n_sim} podobných, {n_pl} s rovnakou ŠPZ. Originály ostali nedotknuté."
