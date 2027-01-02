"""System utilisation: CPU, RAM, GPU and VRAM, sampled in the background."""
from __future__ import annotations

import glob
import os
import threading
import time
from collections import deque

from . import hardware

INTERVAL = 2.0
# History the dashboard can show: seconds per point and points kept. Longer ranges hold averages.
# Kept in memory only, so it starts empty after a restart.
RANGES = {"2m": (INTERVAL, 60), "15m": (15.0, 60), "1h": (60.0, 60)}
METRICS = ("cpu", "gpu", "enc", "dec", "vram", "ram")

# Moments worth marking on the timeline: a job entering a stage, or ending.
_events: deque = deque(maxlen=600)


def mark(label: str, job: int | None = None) -> None:
    _events.append({"t": round(time.time(), 1), "label": label, "job": job})


# Every raw sample of the last twelve hours, for the average load during one step of a job:
# (time, CPU, GPU encoder, GPU decoder), each a percentage or None.
_loads: deque = deque(maxlen=int(12 * 3600 / INTERVAL))


def average(start: float, end: float) -> dict:
    """Average load of the whole host between two moments, from the samples taken in between.

    The figures cover everything running on the machine, not one job: steps of different files
    overlap, which is why every step also records when it began and ended. Keys are left out
    where nothing was reported (no GPU telemetry, or a step shorter than one sample).
    """
    sums, counts = {}, {}
    for t, cpu, enc, dec in list(_loads):
        if start <= t <= end + INTERVAL:
            for key, value in (("cpu_pct", cpu), ("gpu_encoder_pct", enc), ("gpu_decoder_pct", dec)):
                if value is not None:
                    sums[key] = sums.get(key, 0.0) + value
                    counts[key] = counts.get(key, 0) + 1
    return {key: round(sums[key] / counts[key], 1) for key in sums}


def cpu_facts() -> dict:
    """The processor's name and how many threads this container may use. Unknown parts are left out."""
    facts: dict = {}
    try:
        with open("/proc/cpuinfo") as fh:
            for line in fh:
                if line.lower().startswith(("model name", "hardware", "cpu model")):
                    facts["model"] = line.split(":", 1)[1].strip()
                    break
    except OSError:
        pass
    if os.cpu_count():
        facts["threads"] = os.cpu_count()
    try:
        facts["threads_available"] = len(os.sched_getaffinity(0))
    except (AttributeError, OSError):
        pass
    return facts


class _Series:
    """One range of history: raw samples, or averages over fixed spans of time."""

    def __init__(self, seconds: float, count: int):
        self.seconds, self.points = seconds, deque(maxlen=count)
        self._span, self._sums, self._counts = None, {}, {}

    def _average(self) -> dict:
        return {"t": round((self._span + 0.5) * self.seconds),
                **{k: round(self._sums[k] / self._counts[k], 1) if self._counts.get(k) else None for k in METRICS}}

    def add(self, point: dict) -> None:
        if self.seconds <= INTERVAL:
            self.points.append(point)
            return
        span = int(point["t"] // self.seconds)
        if span != self._span:
            if self._span is not None:
                self.points.append(self._average())
            self._span, self._sums, self._counts = span, {}, {}
        for key in METRICS:
            if point.get(key) is not None:
                self._sums[key] = self._sums.get(key, 0.0) + point[key]
                self._counts[key] = self._counts.get(key, 0) + 1

    def view(self) -> list[dict]:
        """Finished points plus the span still filling, so the line reaches the present."""
        points = list(self.points)
        if self.seconds > INTERVAL and self._span is not None:
            points.append(self._average())
        return points


def _cpu_times() -> tuple[int, int]:
    with open("/proc/stat") as fh:
        parts = [int(x) for x in fh.readline().split()[1:]]
    idle = parts[3] + (parts[4] if len(parts) > 4 else 0)
    return sum(parts), idle


MEMINFO = "/proc/meminfo"
ARCSTATS = "/proc/spl/kstat/zfs/arcstats"      # present on hosts running ZFS, and readable from inside a container
CGROUP = "/sys/fs/cgroup"                       # this container's own memory accounting


def _number(path: str, key: str | None = None, field: int = 1) -> int | None:
    """An integer from a kernel file: the whole file, or the given field of the line that starts with `key`."""
    try:
        with open(path) as fh:
            if key is None:
                return int(fh.read().split()[0])
            for line in fh:
                parts = line.split()
                if parts and parts[0].rstrip(":") == key:
                    return int(parts[field])
    except (OSError, ValueError, IndexError):
        pass
    return None


HWMON = "/sys/class/hwmon"                      # host sensors; normally readable from inside a container
THERMAL = "/sys/class/thermal"
CPU_SENSORS = ("coretemp", "k10temp", "zenpower", "zenpower3", "cpu_thermal", "k8temp")
PACKAGE_LABELS = ("package id", "tctl", "tdie")  # the processor as a whole, where the sensor names one


def cpu_temperature() -> float | None:
    """The processor's temperature in degrees Celsius, or None when the host exposes no reading.

    Read from the kernel's own sensor drivers: the whole-processor reading where one is
    labelled (Intel "Package id", AMD "Tctl" or "Tdie"), otherwise the hottest core. Falls
    back to the kernel's x86 package thermal zone.
    """
    best: float | None = None
    try:
        chips = sorted(os.listdir(HWMON))
    except OSError:
        chips = []
    for chip in chips:
        base = os.path.join(HWMON, chip)
        try:
            with open(os.path.join(base, "name")) as fh:
                if fh.read().strip() not in CPU_SENSORS:
                    continue
            inputs = sorted(n for n in os.listdir(base) if n.startswith("temp") and n.endswith("_input"))
        except OSError:
            continue
        package, cores = [], []
        for name in inputs:
            value = _number(os.path.join(base, name))
            if value is None or not 0 < value < 150_000:
                continue
            try:
                with open(os.path.join(base, name.replace("_input", "_label"))) as fh:
                    label = fh.read().strip().lower()
            except OSError:
                label = ""
            (package if label.startswith(PACKAGE_LABELS) else cores).append(value / 1000)
        for value in (package or cores):
            best = value if best is None else max(best, value)
    if best is None:
        try:
            zones = sorted(os.listdir(THERMAL))
        except OSError:
            zones = []
        for zone in zones:
            base = os.path.join(THERMAL, zone)
            try:
                with open(os.path.join(base, "type")) as fh:
                    if fh.read().strip() != "x86_pkg_temp":
                        continue
            except OSError:
                continue
            value = _number(os.path.join(base, "temp"))
            if value is not None and 0 < value < 150_000:
                best = value / 1000 if best is None else max(best, value / 1000)
    return None if best is None else round(best, 1)


def _own_memory() -> int | None:
    """Memory charged to this container, without file cache the kernel can drop (the figure `docker stats` shows)."""
    for usage, stat, key in ((f"{CGROUP}/memory.current", f"{CGROUP}/memory.stat", "inactive_file"),
                             (f"{CGROUP}/memory/memory.usage_in_bytes", f"{CGROUP}/memory/memory.stat", "total_inactive_file")):
        used = _number(usage)
        if used is not None:
            return max(0, used - (_number(stat, key) or 0))
    return None


def _memory() -> dict:
    """Host memory split into what this app uses, the ZFS cache, everything else, and free.

    On a ZFS host the cache (ARC) counts as used memory although it is given back on demand,
    which makes a plain used figure look alarming. Parts that cannot be read are None and the
    rest still add up: without ARC statistics the cache is simply part of "other".
    """
    total = (_number(MEMINFO, "MemTotal") or 0) * 1024
    available = (_number(MEMINFO, "MemAvailable") or 0) * 1024
    used = max(0, total - available)
    app, cache = _own_memory(), _number(ARCSTATS, "size", 2)
    if cache is not None:
        cache = min(cache, used)
    if app is not None:
        app = min(app, used - (cache or 0))
    return {"total": total, "used": used, "free": total - used, "app": app, "zfs_cache": cache,
            "other": used - (app or 0) - (cache or 0)}


def _amd_gpus() -> list[dict]:
    """AMD cards expose load and VRAM through sysfs when /dev/dri and /sys are visible."""
    gpus = []
    for busy in sorted(glob.glob("/sys/class/drm/card[0-9]/device/gpu_busy_percent")):
        base = busy.rsplit("/", 1)[0]
        try:
            read = lambda name: int(open(f"{base}/{name}").read().strip())
            gpus.append({"name": "AMD GPU", "load": float(read("gpu_busy_percent")), "encoder_load": None, "decoder_load": None,
                         "mem_used_mb": read("mem_info_vram_used") / 1048576, "mem_total_mb": read("mem_info_vram_total") / 1048576,
                         "temp_c": None})
        except (OSError, ValueError):
            continue
    return gpus


class Sampler:
    def __init__(self):
        self._lock = threading.Lock()
        self._latest: dict = {"cpu": None, "cpu_temp_c": None, "ram_used": 0, "ram_total": 0, "memory": None, "gpus": []}
        self._series = {name: _Series(seconds, count) for name, (seconds, count) in RANGES.items()}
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
            sample: dict = {"cpu": None, "cpu_temp_c": cpu_temperature(), "ram_used": 0, "ram_total": 0, "memory": None, "gpus": []}
            try:
                total, idle = _cpu_times()
                if total > last_total:
                    sample["cpu"] = round(100 * (1 - (idle - last_idle) / (total - last_total)), 1)
                last_total, last_idle = total, idle
                memory = _memory()
                sample["memory"] = memory
                sample["ram_used"], sample["ram_total"] = memory["used"], memory["total"]
            except OSError:
                pass
            sample["gpus"] = hardware.gpu_stats() or _amd_gpus()
            gpu = sample["gpus"][0] if sample["gpus"] else {}
            point = {"t": round(time.time()), "cpu": sample["cpu"],
                     "ram": round(100 * sample["ram_used"] / sample["ram_total"], 1) if sample["ram_total"] else None,
                     "gpu": gpu.get("load"), "enc": gpu.get("encoder_load"), "dec": gpu.get("decoder_load"),
                     "vram": round(100 * gpu["mem_used_mb"] / gpu["mem_total_mb"], 1) if gpu.get("mem_total_mb") else None}
            _loads.append((time.time(), point["cpu"], point["enc"], point["dec"]))
            with self._lock:
                self._latest = sample
                for series in self._series.values():
                    series.add(point)

    def history(self, name: str = "2m") -> dict:
        """Points and marked moments for one range. `seconds` is the width of the window."""
        name = name if name in RANGES else "2m"
        seconds = RANGES[name][0] * RANGES[name][1]
        with self._lock:
            points = self._series[name].view()
        start = time.time() - seconds
        return {"range": name, "seconds": seconds, "points": [p for p in points if p["t"] >= start],
                "events": [e for e in list(_events) if e["t"] >= start]}

    def latest(self) -> dict:
        """The newest sample alone, without the history."""
        with self._lock:
            return dict(self._latest)

    def snapshot(self) -> dict:
        recent = self.history("2m")
        with self._lock:
            return {**self._latest, "history": recent["points"], "events": recent["events"]}
