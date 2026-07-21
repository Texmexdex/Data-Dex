"""Detect the user's hardware and recommend a local model that fits.

No third-party dependencies required; uses only the standard library plus
optional detection of installed tools (Ollama / LM Studio CLI).
"""
from __future__ import annotations

import ctypes
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field


@dataclass
class ModelChoice:
    label: str
    ollama_id: str
    lmstudio_hint: str
    min_ram_gb: int
    approx_download_gb: float


# Ordered from largest to smallest so we can pick the best that fits.
MODEL_TIERS = [
    ModelChoice("Qwen2.5 32B (Q4) - very capable", "qwen2.5:32b",
                "Qwen2.5 32B Instruct GGUF (Q4_K_M)", 32, 20.0),
    ModelChoice("Qwen2.5 14B (Q4) - strong balance", "qwen2.5:14b",
                "Qwen2.5 14B Instruct GGUF (Q4_K_M)", 16, 9.0),
    ModelChoice("Llama 3.1 8B (Q4) - solid default", "llama3.1:8b",
                "Meta Llama 3.1 8B Instruct GGUF (Q4_K_M)", 8, 4.9),
    ModelChoice("Llama 3.2 3B (Q4) - lightweight", "llama3.2:3b",
                "Llama 3.2 3B Instruct GGUF (Q4_K_M)", 4, 2.0),
]


def total_ram_gb() -> float:
    try:
        if os.name == "nt":
            class MEMORYSTATUSEX(ctypes.Structure):
                _fields_ = [("dwLength", ctypes.c_ulong),
                            ("dwMemoryLoad", ctypes.c_ulong),
                            ("ullTotalPhys", ctypes.c_ulonglong),
                            ("ullAvailPhys", ctypes.c_ulonglong),
                            ("ullTotalPageFile", ctypes.c_ulonglong),
                            ("ullAvailPageFile", ctypes.c_ulonglong),
                            ("ullTotalVirtual", ctypes.c_ulonglong),
                            ("ullAvailVirtual", ctypes.c_ulonglong),
                            ("ullAvailExtendedVirtual", ctypes.c_ulonglong)]
            status = MEMORYSTATUSEX()
            status.dwLength = ctypes.sizeof(MEMORYSTATUSEX)
            ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(status))
            return round(status.ullTotalPhys / (1024 ** 3), 1)
        return round(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES") / (1024 ** 3), 1)
    except Exception:
        return 8.0


def has_nvidia_gpu() -> bool:
    return shutil.which("nvidia-smi") is not None


def free_disk_gb(path: str = ".") -> float:
    try:
        return round(shutil.disk_usage(path).free / (1024 ** 3), 1)
    except Exception:
        return 0.0


def detect_provider() -> str:
    if shutil.which("lms"):
        return "lmstudio"
    if shutil.which("ollama"):
        return "ollama"
    return "none"


def recommend_model(ram_gb: float | None = None) -> ModelChoice:
    ram_gb = ram_gb if ram_gb is not None else total_ram_gb()
    for tier in MODEL_TIERS:
        if ram_gb >= tier.min_ram_gb:
            return tier
    return MODEL_TIERS[-1]


def summary() -> dict:
    ram = total_ram_gb()
    return {
        "python": sys.version.split()[0],
        "ram_gb": ram,
        "gpu": has_nvidia_gpu(),
        "free_disk_gb": free_disk_gb(),
        "provider": detect_provider(),
        "recommended": recommend_model(ram),
    }
