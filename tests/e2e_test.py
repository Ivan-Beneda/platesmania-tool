"""Lokálny test reálnych modelov. Všetky zápisy smerujú do dočasného priečinka."""

import copy
import shutil
import sqlite3
import sys
import tempfile
from pathlib import Path
from unittest.mock import patch

import piexif
from PIL import Image, ImageDraw, ImageFont

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from app import db, duplicates, exporter, recognize, scanner
from app.config import DEFAULTS, cfg
from app.jobs import Job


def example(folder):
    if folder:
        paths = scanner.list_images(folder)
        if not paths:
            raise ValueError("Priečinok neobsahuje fotky.")
        with Image.open(paths[0]) as source:
            return source.convert("RGB")
    image = Image.new("RGB", (800, 400), "#888")
    draw = ImageDraw.Draw(image)
    draw.rounded_rectangle((145, 140, 655, 268), 12, fill="white", outline="black", width=7)
    try:
        font = ImageFont.truetype("arialbd.ttf", 80)
    except OSError:
        font = ImageFont.truetype("DejaVuSans-Bold.ttf", 80)
    draw.text((400, 200), "BA123AB", font=font, anchor="mm", fill="black")
    return image


def run(root, folder=None):
    original = root / "foto.jpg"
    nested = root / "priečinok č. 1"
    nested.mkdir()
    exif = {
        "Exif": {piexif.ExifIFD.DateTimeOriginal: b"2026:05:14 10:22:33"},
        "GPS": {1: b"N", 2: ((48, 1), (9, 1), (0, 1)), 3: b"E", 4: ((17, 1), (6, 1), (0, 1))},
    }
    image = example(folder)
    image.save(original, quality=95, exif=piexif.dump(exif))
    shutil.copyfile(original, nested / "kópia.jpg")
    image.resize((max(1, image.width * 2 // 3), max(1, image.height * 2 // 3))).save(nested / "menšia.png")
    before = original.read_bytes()
    db.init()
    for fn, args in [(scanner.scan, (str(root),)), (recognize.analyze, ()), (duplicates.find, ()), (exporter.export, ())]:
        job = Job(fn.__name__)
        fn(job, *args)
        print(job.message)
    assert db.stats()["analyzed"] == 3
    assert db.get(2)["dup_kind"] == "exact"
    photo = db.get(1)
    assert photo["taken_at"] == "2026-05-14T10:22:33"
    assert photo["loc_country"] == "SK" and photo["place"]
    if not folder:
        assert photo["plate"] == "BA123AB" and photo["plate_country"] == "SK", photo["plate"]
    assert photo["out_path"] and Path(photo["out_path"]).with_suffix(".txt").is_file()
    assert piexif.ImageIFD.XPComment in piexif.load(photo["out_path"])["0th"]
    assert (cfg.output_dir / "export.csv").is_file()
    assert original.read_bytes() == before
    print("OK")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp, patch.object(cfg, "data", copy.deepcopy(DEFAULTS)):
        cfg.data["data_dir"] = tmp
        connection = sqlite3.connect(":memory:")
        connection.row_factory = sqlite3.Row
        try:
            with patch.object(db, "conn", return_value=connection):
                run(Path(tmp), sys.argv[1] if len(sys.argv) > 1 else None)
        finally:
            connection.close()
