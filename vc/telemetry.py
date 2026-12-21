"""System utilisation: CPU, RAM, GPU and VRAM, sampled in the background."""
from __future__ import annotations

import glob
import threading
import time
from collections import deque

from . import hardware

INTERVAL = 2.0
HISTORY = 60  # samples kept, two minutes at the default interval


def _cpu_times() -> tuple[int, int]:
    with open("/proc/stat") as fh:
        parts = [int(x) for x in fh.readline().split()[1:]]
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
    return sum(parts), idle


def _memory() -> tuple[int, int]:
    values = {}
    with open("/proc/meminfo") as fh:
        for line in fh:
            key, _, rest = line.partition(":")
            if key in ("MemTotal", "MemAvailable"):
                values[key] = int(rest.split()[0]) * 1024
    total = values.get("MemTotal", 0)
    return total - values.get("MemAvailable", 0), total


def _amd_gpus() -> list[dict]:
    """AMD cards expose load and VRAM through sysfs when /dev/dri and /sys are visible."""
    gpus = []
    for busy in sorted(glob.glob("/sys/class/drm/card[0-9]/device/gpu_busy_percent")):
        base = busy.rsplit("/", 1)[0]
        try:
            read = lambda name: int(open(f"{base}/{name}").read().strip())
            gpus.append({"name": "AMD GPU", "load": float(read("gpu_busy_percent")), "encoder_load": None,
                         "mem_used_mb": read("mem_info_vram_used") / 1048576, "mem_total_mb": read("mem_info_vram_total") / 1048576,
                         "temp_c": None})
        except (OSError, ValueError):
            continue
    return gpus


class Sampler:
    def __init__(self):
        self._lock = threading.Lock()
        self._latest: dict = {"cpu": None, "ram_used": 0, "ram_total": 0, "gpus": []}
        self._history: deque = deque(maxlen=HISTORY)
        self._stop = threading.Event()

    def start(self) -> None:
        threading.Thread(target=self._loop, name="vc-telemetry", daemon=True).start()

    def stop(self) -> None:
        self._stop.set()

    def _loop(self) -> None:
        try:
            last_total, last_idle = _cpu_times()
        except OSError:
            last_total = last_idle = 0
        while not self._stop.wait(INTERVAL):
            sample: dict = {"cpu": None, "ram_used": 0, "ram_total": 0, "gpus": []}
            try:
                total, idle = _cpu_times()
                if total > last_total:
                    sample["cpu"] = round(100 * (1 - (idle - last_idle) / (total - last_total)), 1)
                last_total, last_idle = total, idle
                sample["ram_used"], sample["ram_total"] = _memory()
            except OSError:
                pass
            sample["gpus"] = hardware.gpu_stats() or _amd_gpus()
            gpu = sample["gpus"][0] if sample["gpus"] else {}
            point = {"t": round(time.time()), "cpu": sample["cpu"],
                     "ram": round(100 * sample["ram_used"] / sample["ram_total"], 1) if sample["ram_total"] else None,
                     "gpu": gpu.get("load"),
                     "vram": round(100 * gpu["mem_used_mb"] / gpu["mem_total_mb"], 1) if gpu.get("mem_total_mb") else None}
            with self._lock:
                self._latest = sample
                self._history.append(point)

    def snapshot(self) -> dict:
        with self._lock:
            return {**self._latest, "history": list(self._history)}
