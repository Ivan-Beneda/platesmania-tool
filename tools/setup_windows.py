"""Prvé spustenie z lokálneho Windows launchera, po vytvorení prostredia cez uv sync."""
from __future__ import annotations

import json
import os
import socket
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROGRESS = {
    "model.pt": (66, "Sťahujem klasifikátor európskych áut…"),
    "text_model_fp16.onnx": (72, "Sťahujem model na prípravu katalógu…"),
    "tokenizer.json": (76, "Pripravujem názvy áut…"),
    "vision_model_fp16.onnx": (87, "Sťahujem obrazový model vozidiel…"),
}
_current = 45


class SetupError(Exception):
    """Správa pre okno inštalátora bez cudzích výpisov a adries s tokenmi."""


def step(number: int, message: str) -> None:
    global _current
    _current = max(_current, number)
    print(f"STEP|{_current}|{message}", flush=True)


def run_tool(command: list, label: str) -> None:
    # Vlastný interpreter launchera. Nepouži aktívne prostredie ani cudzie indexy balíkov.
    env = {k: v for k, v in os.environ.items()
           if k not in {"VIRTUAL_ENV", "CONDA_PREFIX", "PYTHONHOME", "PYTHONPATH", "NODE_OPTIONS"}
           and (not k.startswith("UV_") or k in {"UV_CACHE_DIR", "UV_PYTHON_INSTALL_DIR"})
           and not k.endswith("PLAYWRIGHT_DOWNLOAD_HOST") and not k.startswith("PLAYWRIGHT_CHROMIUM_")}
    env.update(UV_PYTHON=sys._base_executable, UV_PYTHON_DOWNLOADS="never",
               UV_NO_CONFIG="1", UV_NO_PROGRESS="1", UV_NO_ENV_FILE="1",
               UV_HTTP_TIMEOUT="180", PYTHONUTF8="1", PYTHONNOUSERSITE="1", PYTHONDONTWRITEBYTECODE="1",
               PLAYWRIGHT_SKIP_BROWSER_GC="1", PLAYWRIGHT_DOWNLOAD_CONNECTION_TIMEOUT="120000")
    reason = "Skontrolujte pripojenie na internet a voľné miesto na disku."
    with subprocess.Popen(command, cwd=ROOT, env=env, stdin=subprocess.DEVNULL,
                          stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                          encoding="utf-8", errors="replace", creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0)) as proc:
        for line in proc.stdout:
            line = line.strip()
            if line.startswith("Sťahujem ") and line.rsplit("/", 1)[-1] in PROGRESS:
                step(*PROGRESS[line.rsplit("/", 1)[-1]])
            elif line == "ConvNeXt 117 OK":
                step(71, "Klasifikátor európskych áut je pripravený.")
            elif line.startswith("Rozšírený katalóg ") and line[-3:] in ("1/3", "2/3", "3/3"):
                step(76 + 3 * int(line[-3]), f"Pripravujem katalóg vozidiel ({line[-3:]})…")
            elif "SHA-256" in line or "Nesúhlasí zoznam" in line:
                reason = "Model alebo katalóg neprešiel kontrolou integrity."
            elif "No space left" in line or "WinError 112" in line:
                reason = "Na disku nie je dosť voľného miesta."
            elif "WinError 5" in line or "Permission denied" in line:
                reason = "Aplikácia nemá prístup na zápis do priečinka."
            elif "DLL load failed" in line or "WinError 126" in line:
                reason = "Skontrolujte inštaláciu Microsoft Visual C++ Redistributable x64."
        if proc.wait():
            raise SetupError(f"{label} sa nepodarilo pripraviť. {reason}")


def chromium_ready() -> bool:
    from playwright.sync_api import sync_playwright

    with sync_playwright() as pw:
        return Path(pw.chromium.executable_path).is_file()


def warm_plates() -> None:
    import numpy as np
    from app import recognize

    # Oba modely načítaj z vyrovnávacej pamäte alebo z oficiálnych zdrojov fast-alpr.
    previous = socket.getdefaulttimeout()
    try:
        socket.setdefaulttimeout(120)
        alpr = recognize.get_alpr(use_gpu=False)
    finally:
        socket.setdefaulttimeout(previous)
    step(51, "Overujem detektor a čítanie ŠPZ na procesore…")
    types = {"tensor(float)": np.float32, "tensor(uint8)": np.uint8, "tensor(float16)": np.float16}
    for model in (alpr.detector.detector.model, alpr.ocr.ocr_model.model):
        entry = model.get_inputs()[0]
        shape = [size if isinstance(size, int) else 1 for size in entry.shape]
        model.run(None, {entry.name: np.zeros(shape, dtype=types[entry.type])})


def prepare() -> None:
    step(45, "Pripravujem modely na rozpoznávanie ŠPZ…")
    warm_plates()
    step(54, "Kontrolujem prehliadač Chromium…")
    if not chromium_ready():
        step(56, "Sťahujem Chromium pre nahrávanie fotiek…")
        run_tool([sys.executable, "-X", "utf8", "-B", "-m", "playwright", "install", "chromium"], "Chromium")
        if not chromium_ready():
            raise SetupError("Prehliadač Chromium sa po inštalácii nenašiel.")

    step(60, "Kontrolujem lokálne modely vozidiel…")
    from app import vehicle

    if vehicle.status()["missing"]:
        uv = ROOT / "uv.exe"
        installer = ROOT / "tools" / "install_vehicle.py"
        if not uv.is_file() or not installer.is_file():
            raise SetupError("Chýba uv.exe alebo inštalátor vozidiel. Spustite úplný balík aplikácie.")
        step(62, "Pripravujem závislosti modelov vozidiel. Prvé spustenie môže trvať niekoľko minút.")
        run_tool([uv, "run", "--script", installer], "Modely vozidiel")
    step(92, "Overujem funkčnosť modelov vozidiel…")
    vehicle._models(False)
    step(95, "Modely aj prehliadač sú pripravené.")


def main() -> int:
    sys.path.insert(0, str(ROOT))
    try:
        # Načítanie app.config nesmie vytvoriť ani prečítať používateľskú konfiguráciu.
        with tempfile.TemporaryDirectory(prefix="plates-setup-") as tmp:
            config = Path(tmp) / "config.json"
            config.write_text(json.dumps({"data_dir": tmp}), encoding="utf-8")
            os.environ["PLATESMANIA_CONFIG"] = str(config)
            from app.config import CONFIG_PATH, cfg
            if CONFIG_PATH != config or cfg["data_dir"] != tmp:
                raise SetupError("Nepodarilo sa oddeliť dočasné nastavenia inštalátora.")
            prepare()
        return 0
    except Exception as exc:
        if isinstance(exc, SetupError):
            message = str(exc)
        elif isinstance(exc, ImportError):
            message = "Skontrolujte závislosti aplikácie a Microsoft Visual C++ Redistributable x64."
        elif _current >= 92:
            message = f"Modely vozidiel neprešli kontrolou ({type(exc).__name__})."
        else:
            stage = "modelov ŠPZ" if _current < 54 else "prehliadača" if _current < 60 else "modelov vozidiel"
            message = f"Príprava {stage} zlyhala ({type(exc).__name__})."
        step(_current, f"Chyba. {message} Skúste znova.")
        print(message, file=sys.stderr, flush=True)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
