"""Spustenie: uv run python -m app.main"""
from __future__ import annotations

import os
import socket
import sys
import threading
import time
import webbrowser

import uvicorn

HOST, PORT = "127.0.0.1", 8765


def main() -> None:
    # pythonw.exe nemá konzolu. Uvicorn aj knižnice modelov očakávajú textové prúdy.
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")
    url = f"http://{HOST}:{PORT}/"
    show = "--no-browser" not in sys.argv
    listener = socket.socket()
    try:
        # Rezervácia portu pred db.init() zabráni tomu, aby druhé spustenie
        # označilo rozpracované fotky prvej inštancie ako prerušené.
        listener.bind((HOST, PORT))
    except OSError:
        listener.close()
        import requests
        try:
            response = requests.get(url + "api/status", timeout=3, allow_redirects=False)
            status = response.json()
            if not all(key in status for key in ("job", "upload", "stats")):
                raise ValueError()
        except (requests.RequestException, ValueError):
            raise SystemExit(f"Port {PORT} nie je dostupný. Skontrolujte, či ho používa iná aplikácia.")
        if show:
            webbrowser.open(url)
        print(f"PlatesMania Tool už beží na {url}")
        return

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
