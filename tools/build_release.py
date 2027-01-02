"""Vytvorenie inštalátora systému Windows x64 iba zo zdrojov a overených závislostí."""
import hashlib
import io
import os
from pathlib import Path
import subprocess
import sys
import tempfile
import tomllib
import urllib.request
import zipfile

from PIL import Image, ImageDraw


ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
UV_URL = ("https://files.pythonhosted.org/packages/bf/58/06a44d31faa6c149eb8ff52b5f8788a1a7ab49a99600d648c49c96d0f53d/"
          "uv-0.14.0-py3-none-win_amd64.whl")
UV_HASH = "bf2aa77b0798ddc74520593c4a89f37deca603761eec08a792587a934f42ecb3"
FACES = "data/models/face_detection_yunet_2023mar.onnx"
FACES_HASH = "8f2383e4dd3cfbb4553ea8718107fc0423210dc964f9f4280604804ed2552fa4"


def icon(path):
    img = Image.new("RGBA", (256, 256))
    draw = ImageDraw.Draw(img)
    draw.rounded_rectangle((4, 25, 252, 231), 52, fill="#225de4")
    for x, dx in ((46, 34), (210, -34)):
        for y, dy in ((77, 23), (179, -23)):
            draw.line([(x, y+dy), (x, y), (x+dx, y)], fill="white", width=13, joint="curve")
    draw.rounded_rectangle((70, 114, 186, 142), 14, fill="white")
    img.save(path, format="ICO", sizes=[(i, i) for i in [16, 24, 32, 48, 64, 128, 256]])


def bundle(dest):
    tracked = subprocess.check_output(["git", "ls-files", "-z", "--", "app"], cwd=ROOT).decode().split("\0")
    files = [p for p in tracked if p.endswith((".py", ".js", ".css", ".html"))]
    files.extend([".python-version", "pyproject.toml", "uv.lock", "README.md",
                  "tools/setup_runtime.ps1", "tools/setup_windows.py", "tools/install_vehicle.py",
                  "data/models/MODELS.md", "data/models/LICENSE-APACHE-2.0.txt", "data/models/vehicles.txt",
                  "data/models/LICENSE-MIT-YuNet.txt", FACES])
    if hashlib.sha256((ROOT / FACES).read_bytes()).hexdigest() != FACES_HASH:
        raise ValueError("Kontrolný súčet modelu tvárí nesúhlasí.")
    catalog = ROOT / "data/models/vehicle-names.npz"
    if catalog.exists():
        # Vektory textových názvov z verejného katalógu, bez fotografií.
        import numpy as np
        with np.load(catalog, allow_pickle=False) as data:
            if set(data.files) != {"names", "vectors"} or data["vectors"].shape != (587, 768):
                raise ValueError("Neočakávaný formát katalógu.")
        files.append("data/models/vehicle-names.npz")
    # Modul, ktorý ešte nie je v Gite, by v inštalátore ticho chýbal.
    missing = {p.relative_to(ROOT).as_posix() for p in (ROOT / "app").rglob("*") if p.suffix in (".py", ".js", ".css", ".html")} - set(files)
    if missing:
        raise ValueError("Najprv pridajte do Gitu: " + ", ".join(sorted(missing)))
    with urllib.request.urlopen(UV_URL, timeout=90) as r:
        wheel = r.read()
    if hashlib.sha256(wheel).hexdigest() != UV_HASH:
        raise ValueError("Kontrolný súčet balíka uv nesúhlasí.")
    with zipfile.ZipFile(io.BytesIO(wheel)) as src, zipfile.ZipFile(dest, "w", zipfile.ZIP_DEFLATED) as out:
        out.writestr("uv.exe", src.read("uv-0.14.0.data/scripts/uv.exe"))
        for name in ("LICENSE-APACHE", "LICENSE-MIT"):
            out.writestr("licenses/uv/" + name, src.read("uv-0.14.0.dist-info/licenses/" + name))
        for filename in sorted(files):
            out.writestr(filename, (ROOT / filename).read_bytes())
    with zipfile.ZipFile(dest) as archive:
        if archive.testzip() is not None or len(archive.namelist()) != len(files)+3:
            raise RuntimeError("Poškodený archív aplikácie.")
    return hashlib.sha256(dest.read_bytes()).hexdigest()


def main():
    compiler = Path(os.environ["WINDIR"]) / "Microsoft.NET/Framework64/v4.0.30319/csc.exe"
    target = Path(sys.argv[1]).resolve() if len(sys.argv) > 1 else ROOT / "dist"
    target.mkdir(exist_ok=True, parents=True)
    exe = target / f"PlatesMania-Tool-{VERSION}-Windows-x64.exe"
    with tempfile.TemporaryDirectory(dir=target, prefix="builder-") as temp:
        temp = Path(temp)
        icon(temp / "app.ico")
        digest = bundle(temp / "app.zip")
        src = (ROOT / "tools/Launcher.cs").read_text(encoding="utf-8")
        src = src.replace("@VERSION@", VERSION).replace("@DIGEST@", digest)
        (temp / "Launcher.cs").write_text(src, encoding="utf-8-sig")
        subprocess.run([compiler, "/nologo", "/target:winexe", "/platform:x64", "/optimize+", "/win32icon:app.ico",
                        "/reference:System.IO.Compression.dll", "/reference:System.IO.Compression.FileSystem.dll",
                        "/reference:System.Drawing.dll", "/reference:System.Windows.Forms.dll", "/resource:app.zip,App",
                        "/out:" + str(exe), "Launcher.cs"], cwd=temp, check=True)
    sha = hashlib.sha256(exe.read_bytes()).hexdigest()
    (target / (exe.name + ".sha256")).write_text(f"{sha}  {exe.name}\n", encoding="ascii")
    print(exe, exe.stat().st_size, sha)


if __name__ == "__main__":
    main()
