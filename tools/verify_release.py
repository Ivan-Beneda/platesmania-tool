"""Skúška hotového inštalátora: nainštaluje ho do dočasného priečinka, prečíta ŠPZ a spustí aplikáciu.

Spustenie na Windows po build_release.py: .venv\\Scripts\\python.exe tools\\verify_release.py
Nainštalovanej aplikácie, jej údajov ani odkazov v ponuke Štart sa nedotkne. Výpis zostane v dist/inštalátor.log.
"""
import hashlib
import json
import shutil
import socket
import subprocess
import sys
import tempfile
import time
import tomllib
import urllib.request
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
EXE = ROOT / "dist" / f"PlatesMania-Tool-{VERSION}-Windows-x64.exe"
START = "import sys; from app import main; main.PORT = int(sys.argv.pop(1)); main.main()"


def serve(python: Path, home: Path) -> None:
    """Spustí nainštalovanú aplikáciu na voľnom porte, overí verziu a rozhranie a ukončí ju ako používateľ."""
    with socket.socket() as probe:
        probe.bind(("127.0.0.1", 0))
        port = probe.getsockname()[1]
    url = f"http://127.0.0.1:{port}"
    with subprocess.Popen([python, "-X", "utf8", "-B", "-c", START, str(port), "--no-browser"], cwd=home) as app:
        try:
            for _ in range(120):
                try:
                    status = json.load(urllib.request.urlopen(url + "/api/status", timeout=5))
                    break
                except OSError:
                    if app.poll() is not None:
                        raise RuntimeError("Aplikácia sa po inštalácii nespustila.") from None
                    time.sleep(.5)
            else:
                raise RuntimeError("Aplikácia po inštalácii neodpovedá.")
            if status["version"] != VERSION or b"PlatesMania Tool" not in urllib.request.urlopen(url, timeout=10).read():
                raise RuntimeError("Nainštalovala sa iná verzia.")
            urllib.request.urlopen(urllib.request.Request(url + "/api/shutdown", b"", {"Origin": url}), timeout=10)
            if app.wait(30):
                raise RuntimeError("Aplikácia sa neukončila správne.")
        finally:
            app.kill()


def main() -> None:
    sys.stdout.reconfigure(errors="replace")
    expected = EXE.with_name(EXE.name + ".sha256").read_text(encoding="ascii").split()[0]
    if hashlib.sha256(EXE.read_bytes()).hexdigest() != expected:
        raise ValueError("Kontrolný súčet inštalátora nesúhlasí.")
    temp = Path(tempfile.mkdtemp(prefix="pm-"))
    with (ROOT / "dist" / "inštalátor.log").open("w", encoding="utf-8") as log:
        def say(text):
            print(text, flush=True)
            print(text, file=log, flush=True)

        def run(*command, cwd=None):
            with subprocess.Popen(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                                  encoding="utf-8", errors="replace") as step:
                for line in step.stdout:
                    say(line.rstrip())
            if step.returncode:
                raise RuntimeError(f"Krok zlyhal s kódom {step.returncode}.")

        try:
            say(f"{EXE.name} {expected}")
            home = temp / "PlatesMania Tool"
            run(EXE, "--verify-install", home)
            python = home / ".venv" / "Scripts" / "python.exe"
            (home / "tests").mkdir()
            shutil.copy(ROOT / "tests" / "e2e_test.py", home / "tests")
            run(python, "-X", "utf8", "-B", "tests/e2e_test.py", cwd=home)
            serve(python, home)
            say("Inštalátor je v poriadku.")
        except Exception as error:
            say(f"CHYBA {error}")
            raise
        finally:
            for _ in range(10):  # Windows môže súbory práve ukončeného programu ešte chvíľu držať.
                shutil.rmtree(temp, ignore_errors=True)
                if not temp.exists():
                    break
                time.sleep(2)
            else:
                say(f"Dočasný priečinok zmažte ručne: {temp}")


if __name__ == "__main__":
    main()
