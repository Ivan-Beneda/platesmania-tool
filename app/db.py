"""SQLite databáza – stav všetkých fotiek (umožňuje pokračovať po prerušení)."""
from __future__ import annotations

import sqlite3
import threading
from datetime import datetime

from .config import cfg

BATCH_MARKER = "Automatické nahrávanie z priečinka"

SCHEMA = """
CREATE TABLE IF NOT EXISTS photos(
    id INTEGER PRIMARY KEY,
    src_path TEXT UNIQUE NOT NULL,
    file_size INTEGER, mtime REAL,
    sha256 TEXT, phash TEXT, width INTEGER, height INTEGER,
    taken_at TEXT, date_src TEXT,
    lat REAL, lon REAL,
    place TEXT, region TEXT, loc_country TEXT,
    plate TEXT, plate_conf REAL, plate_alt TEXT,
    plate_country TEXT, country_conf REAL,
    bbox TEXT, plates_json TEXT,
    make TEXT, model TEXT, car_src TEXT,
    description TEXT,
    stage TEXT DEFAULT 'new',
    review TEXT DEFAULT 'pending',
    dup_of INTEGER, dup_kind TEXT,
    out_path TEXT,
    upload_status TEXT DEFAULT 'none',
    upload_error TEXT, uploaded_at TEXT, upload_url TEXT,
    note TEXT, error TEXT,
    updated_at TEXT
);
CREATE INDEX IF NOT EXISTS ix_stage ON photos(stage);
CREATE INDEX IF NOT EXISTS ix_review ON photos(review);
CREATE INDEX IF NOT EXISTS ix_upload ON photos(upload_status);
CREATE INDEX IF NOT EXISTS ix_sha ON photos(sha256);
CREATE INDEX IF NOT EXISTS ix_plate ON photos(plate);
CREATE TABLE IF NOT EXISTS upload_log(
    id INTEGER PRIMARY KEY,
    photo_id INTEGER, ts TEXT, status TEXT, message TEXT
);
CREATE INDEX IF NOT EXISTS ix_ulog_ts ON upload_log(ts);
"""

EDITABLE = {
    "plate", "plate_conf", "plate_alt", "plate_country", "country_conf", "make", "model", "car_src",
    "taken_at", "date_src", "lat", "lon", "place", "region", "loc_country", "description",
    "review", "note", "upload_status", "upload_error", "uploaded_at", "upload_url",
    "out_path", "dup_of", "dup_kind", "stage", "error", "bbox", "plates_json",
    "sha256", "phash", "width", "height", "file_size", "mtime",
}

_local = threading.local()


def now() -> str:
    return datetime.now().isoformat(timespec="seconds")


def conn() -> sqlite3.Connection:
    c = getattr(_local, "conn", None)
    if c is None:
        path = cfg.data_dir / "photos.db"
        c = sqlite3.connect(str(path), timeout=60, check_same_thread=False)
        c.row_factory = sqlite3.Row
        c.execute("PRAGMA journal_mode=WAL")
        c.execute("PRAGMA synchronous=NORMAL")
        c.execute("PRAGMA busy_timeout=60000")
        _local.conn = c
    return c


def init() -> None:
    c = conn()
    c.executescript(SCHEMA)
    # Položky, ktoré sa práve nahrávali pri páde aplikácie -> treba skontrolovať ručne
    c.execute("UPDATE photos SET upload_status='check', upload_error='Aplikácia bola prerušená počas nahrávania – over na PlatesMania, či sa fotka nahrala.' WHERE upload_status='uploading'")
    # Po reštarte nemiešaj rozpracovanú dávku so samostatným ručným poradím.
    c.execute("""UPDATE photos SET upload_status='none', review='pending',
                 upload_error='Dávka bola prerušená pred nahraním. Vyberte priečinok znova.'
                 WHERE upload_status='queued' AND upload_error=?""", (BATCH_MARKER,))
    c.commit()


def q(sql: str, params=()) -> list[dict]:
    return [dict(r) for r in conn().execute(sql, params).fetchall()]


def q1(sql: str, params=()):
    r = conn().execute(sql, params).fetchone()
    return dict(r) if r else None


def x(sql: str, params=()) -> int:
    c = conn()
    cur = c.execute(sql, params)
    c.commit()
    return cur.rowcount


def update(pid: int, commit: bool = True, **fields) -> None:
    fields = {k: v for k, v in fields.items() if k in EDITABLE}
    if not fields:
        return
    fields["updated_at"] = now()
    cols = ", ".join(f"{k}=?" for k in fields)
    c = conn()
    c.execute(f"UPDATE photos SET {cols} WHERE id=?", (*fields.values(), pid))
    if commit:
        c.commit()


def get(pid: int) -> dict | None:
    return q1("SELECT * FROM photos WHERE id=?", (pid,))


def log_upload(pid: int | None, status: str, message: str = "") -> None:
    x("INSERT INTO upload_log(photo_id, ts, status, message) VALUES(?,?,?,?)", (pid, now(), status, message))


# ---------- filtre pre zoznam / hromadné operácie ----------

def needs_review_sql() -> tuple[str, list]:
    r = cfg["recognition"]
    return (
        "(plate IS NULL OR plate='' OR COALESCE(plate_conf,0) < ? OR plate_country IS NULL OR plate_country='' "
        "OR COALESCE(country_conf,0) < ? OR (plate_alt IS NOT NULL AND plate_alt<>''))",
        [r["min_plate_conf"], r["min_country_conf"]],
    )


def build_where(f: dict) -> tuple[str, list]:
    conds: list[str] = []
    params: list = []
    view = (f or {}).get("view") or "all"
    if view == "review":
        nr, p = needs_review_sql()
        conds.append(f"review='pending' AND stage='analyzed' AND {nr}")
        params += p
    elif view == "held":
        conds.append("review='pending' AND upload_status='none' AND COALESCE(upload_error,'')<>''")
    elif view == "pending":
        conds.append("review='pending'")
    elif view == "ok":
        conds.append("review='ok'")
    elif view == "skip":
        conds.append("review='skip'")
    elif view == "noplate":
        conds.append("stage='analyzed' AND (plate IS NULL OR plate='')")
    elif view == "nomake":
        conds.append("stage='analyzed' AND (make IS NULL OR make='')")
    elif view == "dups":
        conds.append("dup_of IS NOT NULL")
    elif view == "nogps":
        conds.append("(lat IS NULL OR lon IS NULL)")
    elif view == "noplace":
        conds.append("(place IS NULL OR place='')")
    elif view == "nodate":
        conds.append("(taken_at IS NULL OR date_src<>'exif')")
    elif view == "queued":
        conds.append("upload_status='queued'")
    elif view == "uploaded":
        conds.append("upload_status='done'")
    elif view == "failed":
        conds.append("upload_status IN ('failed','check')")
    elif view == "errors":
        conds.append("stage='error'")
    elif view == "new":
        conds.append("stage IN ('new','scanned')")
    elif view != "all":
        return "0=1", []
    qs = ((f or {}).get("q") or "").strip()
    if qs:
        like = "%" + qs.replace("!", "!!").replace("%", "!%").replace("_", "!_") + "%"
        columns = ("src_path", "plate", "place", "make", "model", "plate_country")
        conds.append("(" + " OR ".join(f"{col} LIKE ? ESCAPE '!'" for col in columns) + ")")
        params += [like] * 6
    ids = (f or {}).get("ids")
    if "ids" in (f or {}) and not ids:
        return "0=1", []
    if ids:
        ids = [int(i) for i in ids]
        conds.append(f"id IN ({','.join('?' * len(ids))})")
        params += ids
    return (" AND ".join(conds) or "1=1"), params


def stats() -> dict:
    s = q1("""
        SELECT COUNT(*) total,
          SUM(stage IN ('new','scanned')) not_analyzed,
          SUM(stage='analyzed') analyzed,
          SUM(stage='error') errors,
          SUM(review='ok') approved,
          SUM(review='skip') skipped,
          SUM(dup_of IS NOT NULL AND dup_kind IN ('exact','similar')) dups,
          SUM(dup_kind='same_plate') same_plate,
          SUM(lat IS NOT NULL) with_gps,
          SUM(out_path IS NOT NULL) exported,
          SUM(upload_status='queued') queued,
          SUM(upload_status='done') uploaded,
          SUM(upload_status='failed') upload_failed,
            SUM(upload_status='check') upload_check,
            SUM(review='pending' AND upload_status='none' AND COALESCE(upload_error,'')<>'') held
        FROM photos""") or {}
    nr, p = needs_review_sql()
    s["needs_review"] = (q1(f"SELECT COUNT(*) n FROM photos WHERE review='pending' AND stage='analyzed' AND {nr}", p) or {}).get("n", 0)
    return {k: (v or 0) for k, v in s.items()}
