"""Premenovanie pôvodných súborov podľa ŠPZ.

Zapína ho používateľ. Mení sa iba názov, obsah fotky nikdy. Prvý názov zostáva v databáze, takže sa dá vrátiť.
"""
from __future__ import annotations

import os
import time
from itertools import count
from pathlib import Path

from . import db, exporter

READY = "review='ok' AND COALESCE(plate,'')<>'' AND upload_status<>'uploading'"
RENAMED = "orig_name IS NOT NULL AND upload_status<>'uploading'"


def _free(src: Path, base: str) -> Path:
    """Voľný názov v tom istom priečinku. Ďalšia fotka rovnakej ŠPZ dostane číslo."""
    for i in count(1):
        dst = src.with_name(f"{base}{src.suffix}" if i == 1 else f"{base}-{i}{src.suffix}")
        if os.path.normcase(dst) == os.path.normcase(src):
            return dst
        if not dst.exists() and not db.q1("SELECT 1 FROM photos WHERE src_path=?", (str(dst),)):
            return dst


def _rename(row: dict, base: str, orig_name: str | None) -> bool:
    src = Path(row["src_path"])
    dst = _free(src, base)
    if str(dst) == str(src):
        if not orig_name:
            db.update(row["id"], orig_name=None)
        return False
    for attempt in range(5):
        try:
            src.rename(dst)
            break
        except PermissionError:  # Windows nepremenuje súbor, z ktorého sa práve číta náhľad.
            if attempt == 4:
                raise
            time.sleep(.15)
    try:
        db.x("UPDATE photos SET src_path=?, orig_name=?, updated_at=? WHERE id=?",
             (str(dst), orig_name, db.now(), row["id"]))
    except Exception:
        dst.rename(src)
        raise
    return True


def rename(row: dict) -> bool:
    return _rename(row, exporter.build_name(row), row.get("orig_name") or Path(row["src_path"]).name)


def restore(row: dict) -> bool:
    return _rename(row, Path(row["orig_name"]).stem, None)


def approved(ids: list[int]) -> None:
    """Po schválení, ak si to používateľ zapol. Obsadený súbor si názov nechá, schválenie tým nezlyhá."""
    from .config import cfg
    if not cfg["automation"]["rename_files"]:
        return
    for pid in ids:
        row = db.get(pid)
        try:
            if row and row["review"] == "ok" and row["plate"] and row["upload_status"] != "uploading":
                rename(row)
        except OSError:
            pass


def run(job, back: bool = False) -> None:
    """Premenuje schválené fotky alebo vráti pôvodné názvy."""
    rows = db.q(f"SELECT * FROM photos WHERE {RENAMED if back else READY} ORDER BY id")
    job.total = len(rows)
    done, failed, reason = 0, 0, ""
    for row in rows:
        job.check()
        try:
            done += restore(row) if back else rename(row)
        except OSError as exc:
            failed += 1
            reason = reason or f"{Path(row['src_path']).name}: {exc.strerror or exc}"
        job.step(1, f"Premenúvam {job.done + 1}/{job.total}")
    job.message = (f"{'Vrátené názvy' if back else 'Premenované súbory'}: {done}."
                   + (f" Nepodarilo sa: {failed}. {reason}" if failed else ""))
