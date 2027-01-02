"""Výber lokálneho zariadenia a limitov pre všetky modely ONNX."""
from __future__ import annotations

import os
import subprocess
from functools import lru_cache

import psutil

CPU = "CPUExecutionProvider"
CUDA = "CUDAExecutionProvider"
DML = "DmlExecutionProvider"


@lru_cache(maxsize=1)
def _nvidia() -> tuple[str, int]:
    try:
        info = subprocess.run(
            ["nvidia-smi", "--query-gpu=name,memory.total", "--format=csv,noheader,nounits"],
            timeout=20,  # Uspatá karta v notebooku sa prebúdza aj niekoľko sekúnd. Kratší limit by celé spustenie nechal na procesore.
            capture_output=True, text=True, check=True,
            creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
        )
        name, memory = info.stdout.splitlines()[0].rsplit(",", 1)
        return name.strip(), int(memory.strip())
    except (OSError, ValueError, IndexError, subprocess.SubprocessError):
        return "", 0


@lru_cache(maxsize=1)
def hardware() -> dict:
    import onnxruntime as ort

    available = ort.get_available_providers()
    name, vram = _nvidia() if CUDA in available else ("", 0)
    candidate = CUDA if name else DML if DML in available else CPU
    try:
        cpu = len(psutil.Process().cpu_affinity())
    except (AttributeError, psutil.Error):
        cpu = os.cpu_count() or 1
    return {"candidate": candidate, "gpu_name": name or ("DirectML" if candidate == DML else ""),
            "vram_mb": vram, "available": candidate != CPU, "cpu_count": max(1, cpu)}


def worker_count(requested: int = 0) -> int:
    # Dve fotky vo fronte na vlákno, ďalší priestor na dekompresiu, modely a systém.
    cap = min(12, hardware()["cpu_count"] // 2, psutil.virtual_memory().available // (1536 * 1024**2))
    return max(1, min(int(requested or cap), cap))


@lru_cache(maxsize=1)
def _preload() -> None:
    import onnxruntime as ort

    # Použi iba DLL z nainštalovaných NVIDIA balíkov, bez úpravy systémového PATH.
    ort.preload_dlls(directory="")


def providers(use_gpu: bool = True) -> list[str]:
    if not use_gpu:
        return [CPU]
    candidate = hardware()["candidate"]
    if candidate == CUDA:
        try:
            _preload()
        except (OSError, RuntimeError, AttributeError):
            return [CPU]
    return [candidate, CPU] if candidate != CPU else [CPU]


def session_options(use_gpu: bool = True):
    import onnxruntime as ort

    hw = hardware()
    options = ort.SessionOptions()
    options.execution_mode = ort.ExecutionMode.ORT_SEQUENTIAL
    options.inter_op_num_threads = 1
    gpu = use_gpu and hw["available"]
    options.intra_op_num_threads = 1 if gpu else min(12, max(1, hw["cpu_count"] - 1))
    options.add_session_config_entry("session.intra_op.allow_spinning", "0")
    if gpu and hw["candidate"] == DML:
        options.enable_mem_pattern = False
    return options
