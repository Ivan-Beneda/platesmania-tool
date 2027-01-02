"""Jednoduchý správca dlhých úloh na pozadí (skenovanie, rozpoznávanie, export...)."""
from __future__ import annotations

import threading
import time
import traceback


class Cancelled(Exception):
    pass


class Job:
    def __init__(self, name: str):
        self.name = name
        self.id = str(time.time_ns())
        self.total = 0
        self.done = 0
        self.message = ""
        self.state = "running"
        self.error = ""
        self.phase = ""
        self.result: dict = {}
        self.publishing = False
        self.pending: set[int] = set()  # fotky, ktoré úloha ešte len spracuje, sa zatiaľ nedajú upraviť
        self.started = time.time()
        self.finished: float | None = None
        self._cancel = False

    def step(self, n: int = 1, message: str | None = None) -> None:
        self.done += n
        if message is not None:
            self.message = message
        if self._cancel:
            raise Cancelled()

    def check(self) -> None:
        if self._cancel:
            raise Cancelled()

    def to_dict(self) -> dict:
        el = (self.finished or time.time()) - self.started
        eta = None
        if self.state == "running" and self.done and self.total:
            eta = el / self.done * (self.total - self.done)
        return {
            "id": self.id, "name": self.name, "total": self.total, "done": self.done, "message": self.message,
            "state": self.state, "error": self.error, "elapsed": round(el), "eta": round(eta) if eta else None,
            "phase": self.phase, "result": self.result.copy(),
        }


class JobManager:
    def __init__(self) -> None:
        self.current: Job | None = None
        self.last: Job | None = None
        self._lock = threading.Lock()

    def busy(self) -> bool:
        return self.current is not None and self.current.state == "running"

    def waits(self, pid: int) -> bool:
        """Fotku bežiaca úloha ešte len spracuje. Dovtedy sa neupravuje ani neodosiela."""
        return self.busy() and pid in self.current.pending

    def waiting(self) -> set[int]:
        return self.current.pending.copy() if self.busy() else set()

    def start(self, name: str, fn, *args, **kwargs) -> bool:
        with self._lock:
            if self.busy():
                return False
            job = Job(name)
            job.publishing = bool(kwargs.get("publish"))
            self.current = job

        def run():
            try:
                fn(job, *args, **kwargs)
                job.state = "done"
            except Cancelled:
                job.state = "cancelled"
                job.message = "Zastavené." + (f" Hotové {job.done} z {job.total}." if job.total else "")
            except Exception as e:  # noqa: BLE001
                job.state = "error"
                job.error = f"{e}\n{traceback.format_exc()}"
                job.message = f"Chyba: {e}"
            finally:
                job.finished = time.time()
                self.last = job

        threading.Thread(target=run, daemon=True, name=f"job-{name}").start()
        return True

    def cancel(self) -> None:
        if self.current:
            self.current._cancel = True

    def status(self) -> dict | None:
        j = self.current or self.last
        return j.to_dict() if j else None


jobs = JobManager()
