"""Spoločný základ testov: dočasný priečinok, vlastné nastavenia a databáza. Bez siete, modelov a skutočných fotiek."""
import hashlib
import io
import json
import socket
import sys
import threading
import time
import unittest
from copy import deepcopy
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

import piexif
from PIL import Image

sys.path[:0] = [str(Path(__file__).resolve().parents[1]), str(Path(__file__).resolve().parent)]

from app import config, db
from app.config import DEFAULTS, cfg


def dms(value):
    degrees, rest = int(value), (value - int(value)) * 60
    return (degrees, 1), (int(rest), 1), (round((rest - int(rest)) * 6000), 100)


def picture(path: Path, size=(1200, 900), seed=60, date="2026:05:02 10:00:00", gps=None, camera=("Samsung", "S23"),
            thumbnail=False) -> Path:
    """Fotka z fotoaparátu: šum namiesto obsahu, aby mala každá iný odtlačok."""
    path.parent.mkdir(parents=True, exist_ok=True)
    Image.effect_noise(size, seed).convert("RGB").save(path, "JPEG" if path.suffix.lower() in (".jpg", ".jpeg") else None)
    if path.suffix.lower() not in (".jpg", ".jpeg"):
        return path
    exif = {"0th": {}, "Exif": {}, "GPS": {}}
    if camera:
        exif["0th"] = {piexif.ImageIFD.Make: camera[0].encode(), piexif.ImageIFD.Model: camera[1].encode()}
    if date:
        exif["Exif"][piexif.ExifIFD.DateTimeOriginal] = date.encode()
    if gps:
        exif["GPS"] = {1: b"N", 2: dms(gps[0]), 3: b"E", 4: dms(gps[1])}
    if thumbnail:
        small = io.BytesIO()
        Image.new("RGB", (160, 120), "red").save(small, "JPEG")
        exif.update({"1st": {piexif.ImageIFD.Compression: 6}, "thumbnail": small.getvalue()})
    piexif.insert(piexif.dump(exif), str(path))
    return path


class LocalServer:
    """Aplikácia na náhodnom porte. Bez životného cyklu, teda bez sledovania priečinka a prehliadača."""

    def __init__(self, lifespan="off"):
        import uvicorn

        from app.server import app

        self.sock = socket.socket()
        self.sock.bind(("127.0.0.1", 0))
        self.url = f"http://127.0.0.1:{self.sock.getsockname()[1]}"
        self.server = uvicorn.Server(uvicorn.Config(app, lifespan=lifespan, log_level="error"))
        self.thread = threading.Thread(target=self.server.run, kwargs={"sockets": [self.sock]}, daemon=True)

    def __enter__(self):
        self.thread.start()
        deadline = time.monotonic() + 15
        while not self.server.started:
            if not self.thread.is_alive() or time.monotonic() > deadline:
                raise RuntimeError("Testovací server sa nespustil.")
            time.sleep(.02)
        return self

    def __exit__(self, *_):
        self.server.should_exit = True
        self.thread.join(timeout=15)
        self.sock.close()


class AppTest(unittest.TestCase):
    def setUp(self):
        self.root = Path(self.enterContext(TemporaryDirectory(ignore_cleanup_errors=True)))
        self.enterContext(patch.object(config, "CONFIG_PATH", self.root / "config.json"))
        self.enterContext(patch.object(cfg, "data", deepcopy(DEFAULTS)))
        cfg.data["data_dir"] = str(self.root / "data")
        self.enterContext(patch.object(db, "_local", threading.local()))
        db.init()
        self.addCleanup(lambda: db.conn().close())

    def photo(self, plate="KK418BH", country="SK", make="Škoda", model="Octavia", size=(1200, 900), name="", **fields) -> int:
        """Rozpoznaná fotka, pri ktorej kontrola nič nenájde."""
        n = (db.q1("SELECT MAX(id) n FROM photos")["n"] or 0) + 1
        path = picture(self.root / (name or f"foto{n}.jpg"), size, 60 + n)
        db.x("INSERT INTO photos(src_path, sha256, width, height, mtime, stage) VALUES(?,?,?,?,?,'analyzed')",
             (str(path), hashlib.sha256(path.read_bytes()).hexdigest(), *size, path.stat().st_mtime))
        pid = db.q1("SELECT MAX(id) id FROM photos")["id"]
        db.update(pid, **{"plate": plate, "plate_conf": .99, "plate_country": country, "country_conf": .99, "make": make,
                          "model": model, "plate_rows": 1, "place": "Trnava", "loc_country": "SK", "lat": 48.377, "lon": 17.587,
                          "gps_src": "exif", "camera": "Samsung|S23", "date_src": "exif", "taken_at": "2026-05-02T10:00:00",
                          "faces": "[]", "watermark": "", **{k: json.dumps(v) if isinstance(v, (list, dict)) else v
                                                             for k, v in fields.items()}})
        return pid
