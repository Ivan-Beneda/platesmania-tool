"""Spustenie: uv run python -m app.main"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

from . import __version__

HOST, PORT = "127.0.0.1", 8765


def _bind() -> socket.socket | None:
    """Rezervácia portu pred db.init() zabráni tomu, aby druhé spustenie označilo rozpracované fotky prvého ako prerušené."""
    listener = socket.socket()
    if os.name != "nt":  # Na Windows by táto voľba dovolila obsadiť port, ktorý už niekto používa.
        listener.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        listener.bind((HOST, PORT))
        listener.listen(64)  # Druhé spustenie tak počká na odpoveď prvého, ktoré sa ešte len načítava.
        return listener
    except OSError:
        listener.close()
        return None


def _running(url: str) -> str | None:
    """Verzia aplikácie, ktorá už na porte beží. None znamená cudzí program."""
    import requests
    try:
        status = requests.get(url + "api/status", timeout=(3, 20), allow_redirects=False).json()
        return status.get("version") or "1.0.0" if all(key in status for key in ("job", "upload", "stats")) else None
    except (requests.RequestException, ValueError, TypeError, AttributeError):
        return None


def _replace(url: str) -> socket.socket | None:
    """Po aktualizácii ukončí staršiu verziu, ktorá by ukazovala zmiešané súbory. Rozrobenú prácu nepreruší."""
    import requests
    try:
        if not requests.post(url + "api/shutdown", headers={"Origin": url.rstrip("/")}, timeout=5).ok:
            return None
    except requests.RequestException:
        return None
    for _ in range(100):
        if listener := _bind():
            return listener
        time.sleep(.3)
    return None


def main() -> None:
    windowed = sys.stdout is None
    # pythonw.exe nemá konzolu. Uvicorn aj knižnice modelov očakávajú textové prúdy.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    url = f"http://{HOST}:{PORT}/"
    show = "--no-browser" not in sys.argv
    listener = _bind()
    if not listener:
        version = _running(url)
        if version == __version__:
            if show:
                webbrowser.open(url)
            print(f"PlatesMania Tool už beží na {url}")
            return
        listener = _replace(url) if version else None
        if not listener:
            reason = (f"Beží staršia verzia {version}, ktorá práve spracúva fotky. Dokončite ju, ukončite v Nastaveniach a spustite "
                      "aplikáciu znova." if version else f"Port {PORT} nie je dostupný. Skontrolujte, či ho používa iná aplikácia.")
            if windowed and sys.platform == "win32":
                import ctypes
                ctypes.windll.user32.MessageBoxW(None, reason, "PlatesMania Tool", 0x40)
            raise SystemExit(reason)

    from .server import app
    server = uvicorn.Server(uvicorn.Config(app, host=HOST, port=PORT, log_level="warning"))
    app.state.server = server

    def open_browser():
        while not server.started and not server.should_exit:
            time.sleep(0.1)
        if server.started:
            webbrowser.open(url)

    if show:
        threading.Thread(target=open_browser, daemon=True).start()
    print(f"\n  PlatesMania Tool · {url}  (ukončenie v Nastaveniach alebo Ctrl+C)\n")
    with listener:
        server.run(sockets=[listener])


if __name__ == "__main__":
    main()
