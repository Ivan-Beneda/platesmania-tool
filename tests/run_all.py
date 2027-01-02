"""Všetky testy za sebou a súhrn na konci.

Spustenie: .venv\\Scripts\\python.exe tests\\run_all.py
Používajú dočasné údaje. Celý výpis zostane v dist/testy.log.
"""
import os
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
STEPS = {
    "Jednotlivé časti": ["-m", "unittest", "discover", "-s", "tests", "-p", "test_*.py"],
    "Celé rozhranie": ["tests/ui_smoke_test.py"],
    "Celé rozhranie pri pomalých odpovediach": ["tests/ui_smoke_test.py", "--slow"],
    "Nahratie priečinka": ["tests/batch_flow_test.py"],
    "Nahratie priečinka s AI": ["tests/batch_flow_test.py", "--ai"],
    "Všeobecný formulár": ["tests/uploader_mock_test.py"],
    "Skutočné modely na ŠPZ": ["tests/e2e_test.py"],
}


def main() -> int:
    sys.stdout.reconfigure(errors="replace")  # Presmerovaný výpis má na Windows kódovanie bez niektorých znakov.
    log = ROOT / "dist" / "testy.log"
    log.parent.mkdir(exist_ok=True)
    summary = []
    with log.open("w", encoding="utf-8") as out:
        def say(text):
            print(text, flush=True)
            print(text, file=out, flush=True)

        say(f"Python {sys.version.split()[0]}, {sys.platform}")
        for name, command in STEPS.items():
            say(f"\n=== {name}")
            begin = time.monotonic()
            with subprocess.Popen([sys.executable, "-X", "utf8", "-B", *command], cwd=ROOT, env=os.environ | {"PYTHONUTF8": "1"},
                                  stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True, encoding="utf-8", errors="replace") as run:
                for line in run.stdout:
                    say(line.rstrip())
            summary.append((run.returncode, f"{'OK   ' if run.returncode == 0 else 'CHYBA'} {name} ({time.monotonic() - begin:.0f} s)"))
        say("\n" + "\n".join(text for _, text in summary))
    return int(any(code for code, _ in summary))


if __name__ == "__main__":
    raise SystemExit(main())
