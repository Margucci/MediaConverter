"""Which CPUs the app's video work may use.

The CPU limit (setting `cpu_limit_pct`) is applied by pinning: every process started for a job
inherits a set of CPUs and cannot run anywhere else, however many threads it starts. That covers
decoding, filters, CPU encoders and scoring alike, which a thread count alone would not.

Two sets are worked out from the settings:

  all      what any video work may use: the limit's share of the CPUs the container may use.
  scoring  `all` without the last few (setting `cpu_scoring_reserve`): quality scoring and the
           search's sample trials stay on these, so a full encode or an audio check running
           beside them always finds CPUs that scoring is not using. Measured on a 2x18-core
           server under a container limit of 28 CPUs: the same 1080p file encoded at 68 fps with
           a search beside it and at 192 fps without (docs/tuning.md).

The reserve is 4 by default. That is enough for an encode whose frames stay on the GPU from
decoder to encoder, which is what the reserve was measured with (an RTX 3050, 28 of 72 threads:
a 2160p encode ran at 73 fps with the encoder 99.9% busy beside searches, and 2160p searches
finished about 15% sooner than with 8, in a comparison that was not a clean one; 1080p showed no
difference). An encode that decodes or converts its frames on the CPU (no NVIDIA card, a failed
self-test, a file that falls back, a CPU encoder) needs more, and nothing has been measured for
it with fewer than 8: while one runs, scoring that starts keeps ENCODE_CPU_RESERVE free
(`Limits.scoring_tight`, chosen in vc/tools.py). A process keeps the CPUs it started with.

CPUs are taken as whole cores with both their threads, alternating between the sockets: for the
same number of threads that gives less work, and less heat, than one thread on twice as many
cores, and heat is what a limit is usually for.

A container can also carry a time quota (Docker's --cpus). When the processes in it use that up,
every one of them is stopped until the next period, which is how scoring slowed the encode above.
So the quota, when there is one, also bounds the number of CPUs used here, and `Limits.notice`
says so when it is the smaller of the two.
"""
from __future__ import annotations

import os
from dataclasses import dataclass
from functools import lru_cache

SYS_CPU = "/sys/devices/system/cpu"
CGROUP = "/sys/fs/cgroup"
MIN_SCORING_THREADS = 2
ENCODE_CPU_RESERVE = 8   # CPUs kept free of scoring while a full encode handles its frames on the CPU

try:  # read once, at import, on the main thread: a thread that is starting a process may be pinned for a moment
    _AVAILABLE: tuple[int, ...] = tuple(sorted(os.sched_getaffinity(0)))
except (AttributeError, OSError):
    _AVAILABLE = tuple(range(os.cpu_count() or 1))


def available() -> tuple[int, ...]:
    """The CPUs this container may run on."""
    return _AVAILABLE


def _read(path: str) -> str:
    try:
        with open(path) as fh:
            return fh.read().strip()
    except OSError:
        return ""


def quota(root: str = CGROUP) -> float | None:
    """The container's CPU time quota, in CPUs (2.5 = two and a half CPUs' worth of time). None when there is none."""
    text = _read(os.path.join(root, "cpu.max")).split()          # cgroup v2: "max 100000" or "2800000 100000"
    if len(text) == 2 and text[0] != "max":
        try:
            return float(text[0]) / float(text[1])
        except (ValueError, ZeroDivisionError):
            return None
    if text:
        return None
    try:                                                          # cgroup v1
        limit = float(_read(os.path.join(root, "cpu", "cpu.cfs_quota_us")))
        period = float(_read(os.path.join(root, "cpu", "cpu.cfs_period_us")))
    except ValueError:
        return None
    return limit / period if limit > 0 and period > 0 else None


def _listed(text: str) -> list[int]:
    """CPU numbers from the kernel's list form: "0,36" or "0-1" or "2-3,38-39"."""
    found: list[int] = []
    for part in text.split(","):
        low, _, high = part.partition("-")
        if low.strip().isdigit():
            found.extend(range(int(low), int(high or low) + 1) if (high or low).strip().isdigit() else [int(low)])
    return found


@lru_cache(maxsize=8)
def cores(cpus: tuple[int, ...], root: str = SYS_CPU) -> tuple[tuple[int, ...], ...]:
    """The CPUs grouped into cores (the threads of one core together), in the order they are taken.

    The order alternates between the sockets, lowest core first on each. Where the kernel does not
    say which CPUs share a core, every CPU counts as its own core.
    """
    wanted = set(cpus)
    by_package: dict[int, dict[tuple[int, ...], None]] = {}
    for cpu in cpus:
        siblings = tuple(sorted(set(_listed(_read(f"{root}/cpu{cpu}/topology/thread_siblings_list"))) & wanted)) or (cpu,)
        if cpu not in siblings:
            siblings = (cpu,)
        package = _read(f"{root}/cpu{cpu}/topology/physical_package_id")
        by_package.setdefault(int(package) if package.lstrip("-").isdigit() else 0, {})[siblings] = None
    queues = [sorted(found) for _, found in sorted(by_package.items())]
    ordered: list[tuple[int, ...]] = []
    while any(queues):
        for queue in queues:
            if queue:
                ordered.append(queue.pop(0))
    return tuple(ordered)


def pick(count: int, cpus: tuple[int, ...] | None = None, root: str = SYS_CPU) -> tuple[int, ...]:
    """`count` CPUs: whole cores with both their threads, alternating between the sockets."""
    cpus = available() if cpus is None else cpus
    chosen: list[int] = []
    for core in cores(cpus, root):
        chosen.extend(core[:max(0, count - len(chosen))])
        if len(chosen) >= count:
            break
    return tuple(chosen)


@dataclass(frozen=True)
class Limits:
    all: tuple[int, ...]         # CPUs any video work may use
    scoring: tuple[int, ...]     # CPUs scoring and sample trials may use
    total: int                   # CPUs the container may run on
    percent: int                 # the setting; 0 = no limit
    reserve: int                 # CPUs of `all` kept free of scoring
    quota: float | None          # the container's own CPU time limit, in CPUs
    by_quota: bool               # the container's limit, not the setting, decided the number
    # Scoring's CPUs while a full encode handles its frames on the CPU: at least ENCODE_CPU_RESERVE kept free. Empty: the same as `scoring`.
    scoring_tight: tuple[int, ...] = ()

    @property
    def notice(self) -> str:
        if not self.by_quota:
            return ""
        asked = "no limit" if not self.percent else f"{self.percent}%"
        return (f"The container itself is limited to {self.quota:g} CPUs, less than Max CPU usage ({asked}) allows, so {len(self.all)} "
                f"threads are used. Work that uses up the container's limit stalls everything in it, so raise or remove that limit "
                f"when Max CPU usage is meant to decide.")

    def public(self) -> dict:
        return {"percent": self.percent, "threads": len(self.all), "scoring_threads": len(self.scoring), "total": self.total,
                "reserve": self.reserve, "reserve_cpu_encode": len(self.all) - len(self.scoring_tight or self.scoring), "quota": self.quota, "notice": self.notice,
                "cpus": list(self.all), "scoring_cpus": list(self.scoring)}


def threads_for(percent: int, total: int) -> int:
    """How many threads a percentage is: 39% of 72 is 28. 0 and 100 mean all of them."""
    return total if not 0 < percent < 100 else max(1, round(total * percent / 100))


def limits(settings: dict, cpus: tuple[int, ...] | None = None, quota_cpus: float | None | str = "read", root: str = SYS_CPU) -> Limits:
    """The CPU sets for these settings. `cpus` and `quota_cpus` are for tests; left out, the machine is read."""
    cpus = available() if cpus is None else cpus
    held = quota() if quota_cpus == "read" else quota_cpus
    percent = int(settings.get("cpu_limit_pct", 0) or 0)
    want = threads_for(percent, len(cpus))
    by_quota = held is not None and int(held) < want
    if by_quota:
        want = max(1, int(held))
    chosen = pick(want, cpus, root)
    # Never more than a third held back, so a small machine keeps most of its CPUs for scoring.
    asked = max(0, int(settings.get("cpu_scoring_reserve", 0) or 0))
    reserve, tight = min(asked, len(chosen) // 3), min(max(asked, ENCODE_CPU_RESERVE), len(chosen) // 3)
    return Limits(all=chosen, scoring=chosen[:len(chosen) - reserve], total=len(cpus), percent=percent, reserve=reserve,
                  quota=held, by_quota=by_quota, scoring_tight=chosen[:len(chosen) - tight])
