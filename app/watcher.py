"""Sledovaný priečinok: nové fotky pridá a rozpozná samo. Nič neodosiela."""
from __future__ import annotations

import json
import os
import threading
from pathlib import Path

from . import db, scanner
from .config import cfg

INTERVAL_S = 15


class Watcher:
    def __init__(self) -> None:
        self.error = ""
        self._stop = threading.Event()
        self._sizes: dict[str, tuple] = {}
        self._lock = threading.Lock()

    def start(self, idle, add) -> None:
        """idle povie, či sa dá začať, add spustí spracovanie zoznamu súborov."""
        self._stop.clear()
        threading.Thread(target=self._loop, args=(idle, add), daemon=True, name="watcher").start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self, idle, add) -> None:
        while not self._stop.wait(INTERVAL_S):
            try:
                if idle() and (files := self.find()):
                    add(files)
            except Exception as exc:  # noqa: BLE001 - sledovanie musí prežiť odpojený disk aj obsadenú úlohu
                self.error = str(exc)

    def status(self) -> dict:
        return {"folder": cfg["automation"]["watch_folder"], "error": self.error}

    # ---------- čo je nové ----------
    def _ignored(self) -> set[str]:
        """Fotky, ktoré v priečinku boli už pri zapnutí sledovania alebo ich používateľ odobral z knižnice."""
        opt, path = cfg["automation"], cfg.data_dir / "watch.json"
        key = f"{Path(opt['watch_folder']).resolve()}|{opt['watch_recursive']}"
        try:
            state = json.loads(path.read_text(encoding="utf-8"))
        except (OSError, ValueError):
            state = {}
        if state.get("folder") != key:
            state = {"folder": key, "ignore": scanner.list_images(opt["watch_folder"], opt["watch_recursive"])}
            path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
        return set(state["ignore"])

    def ignore(self, paths: list[str]) -> None:
        if not cfg["automation"]["watch_folder"] or not paths:
            return
        with self._lock:
            path = cfg.data_dir / "watch.json"
            try:
                state = json.loads(path.read_text(encoding="utf-8"))
                state["ignore"] = sorted({*state["ignore"], *paths})
                path.write_text(json.dumps(state, ensure_ascii=False), encoding="utf-8")
            except (OSError, ValueError, KeyError):
                pass

    def find(self) -> list[str]:
        """Nové súbory, ktoré sa od predošlého pohľadu nezmenili, teda sú už celé."""
        opt = cfg["automation"]
        if not opt["watch_folder"]:
            self._sizes, self.error = {}, ""
            return []
        if not Path(opt["watch_folder"]).is_dir():
            self.error = "Sledovaný priečinok nie je dostupný."
            return []
        self.error = ""
        with self._lock:
            skip = self._ignored()
        known = {os.path.normcase(r["src_path"]) for r in db.q("SELECT src_path FROM photos")}
        sizes, ready = {}, []
        for path in scanner.list_images(opt["watch_folder"], opt["watch_recursive"]):
            if path in skip or os.path.normcase(path) in known:
                continue
            try:
                stat = os.stat(path)
            except OSError:
                continue
            sizes[path] = (stat.st_size, stat.st_mtime)
            if stat.st_size and self._sizes.get(path) == sizes[path]:
                ready.append(path)
        self._sizes = sizes
        return ready


watcher = Watcher()
