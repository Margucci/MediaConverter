"""The CPU limit: which CPUs video work may use, and how many threads scoring starts.

A made-up /sys tree stands in for a server with two sockets, so no test depends on the machine
it runs on, except the two that start a real process to see which CPUs it was given. What each
test checks is stated in its first line.
"""
import os
import subprocess
import sys
import threading

import pytest

from vc import config, cpu, tools


def machine(tmp_path, sockets: int = 2, cores_each: int = 18, numbering: str = "blocks") -> tuple[str, tuple[int, ...]]:
    """A /sys/devices/system/cpu tree: `sockets` x `cores_each` cores x 2 threads.

    "blocks": CPUs 0-17 are socket 0, 18-35 socket 1, and 36-71 are their second threads.
    "alternating": even CPUs are socket 0, odd socket 1; the second threads follow the same way.
    """
    cores = sockets * cores_each
    for n in range(cores * 2):
        core = n % cores
        package = core // cores_each if numbering == "blocks" else core % sockets
        folder = tmp_path / f"cpu{n}" / "topology"
        folder.mkdir(parents=True)
        (folder / "thread_siblings_list").write_text(f"{core},{core + cores}\n")
        (folder / "physical_package_id").write_text(f"{package}\n")
    return str(tmp_path), tuple(range(cores * 2))


def test_a_percentage_becomes_a_thread_count():
    """What it tests: 39% of 72 threads is 28; 0 and 100 both mean every thread; a small share never rounds down to none."""
    assert cpu.threads_for(39, 72) == 28
    assert cpu.threads_for(0, 72) == 72 and cpu.threads_for(100, 72) == 72
    assert cpu.threads_for(50, 72) == 36
    assert cpu.threads_for(1, 4) == 1


@pytest.mark.parametrize("numbering", ["blocks", "alternating"])
def test_whole_cores_are_taken_and_split_evenly_over_both_sockets(tmp_path, numbering):
    """What it tests: 28 threads are 14 cores with both their threads, 7 on each socket, however the kernel numbers them."""
    root, cpus = machine(tmp_path, numbering=numbering)
    chosen = cpu.pick(28, cpus, root)
    assert len(chosen) == len(set(chosen)) == 28
    assert all((n + 36) % 72 in chosen for n in chosen), "a core is used with both threads or not at all"
    socket = {n: int(open(f"{root}/cpu{n}/topology/physical_package_id").read()) for n in cpus}
    assert sorted(sum(1 for n in chosen if socket[n] == s) for s in (0, 1)) == [14, 14]


def test_an_odd_count_takes_one_thread_of_the_last_core(tmp_path):
    """What it tests: the count asked for is the count given, also when it is not a whole number of cores."""
    root, cpus = machine(tmp_path)
    assert len(cpu.pick(5, cpus, root)) == 5
    assert len(cpu.pick(500, cpus, root)) == 72, "never more than there are"


def test_a_machine_that_does_not_describe_its_cores_still_gets_a_set(tmp_path):
    """What it tests: without topology files every CPU counts as its own core, and the limit still holds."""
    assert cpu.pick(3, (0, 1, 2, 3, 4, 5), str(tmp_path / "missing")) == (0, 1, 2)


def test_scoring_keeps_off_the_reserved_cpus(tmp_path):
    """What it tests: with 39% of 72 threads and a reserve of 8, video work has 28 CPUs and scoring 20 of those."""
    root, cpus = machine(tmp_path)
    limits = cpu.limits({"cpu_limit_pct": 39, "cpu_scoring_reserve": 8}, cpus, None, root)
    assert (len(limits.all), len(limits.scoring), limits.reserve, limits.total) == (28, 20, 8, 72)
    assert set(limits.scoring) < set(limits.all)
    assert limits.notice == "" and not limits.by_quota
    report = limits.public()
    assert (report["percent"], report["threads"], report["scoring_threads"], report["total"]) == (39, 28, 20, 72)


def test_no_limit_uses_every_cpu_and_still_reserves(tmp_path):
    """What it tests: the default (0) pins to all 72 threads, with scoring on 64."""
    root, cpus = machine(tmp_path)
    limits = cpu.limits({"cpu_limit_pct": 0, "cpu_scoring_reserve": 8}, cpus, None, root)
    assert (len(limits.all), len(limits.scoring)) == (72, 64)


def test_a_small_machine_gives_up_at_most_a_third(tmp_path):
    """What it tests: a reserve of 8 on a 4-thread machine is cut to 1, so scoring keeps most of the CPUs."""
    root, cpus = machine(tmp_path, sockets=1, cores_each=2)
    limits = cpu.limits({"cpu_limit_pct": 0, "cpu_scoring_reserve": 8}, cpus, None, root)
    assert (len(limits.all), len(limits.scoring), limits.reserve) == (4, 3, 1)
    assert cpu.limits({"cpu_limit_pct": 25, "cpu_scoring_reserve": 8}, cpus, None, root).scoring == (0,)


def test_a_lower_container_limit_decides_and_says_so(tmp_path):
    """What it tests: a container held to 20 CPUs of time bounds the count below a 39% setting, and the notice names both."""
    root, cpus = machine(tmp_path)
    limits = cpu.limits({"cpu_limit_pct": 39, "cpu_scoring_reserve": 8}, cpus, 20.0, root)
    assert len(limits.all) == 20 and limits.by_quota
    assert "limited to 20 CPUs" in limits.notice and "39%" in limits.notice
    higher = cpu.limits({"cpu_limit_pct": 39, "cpu_scoring_reserve": 8}, cpus, 28.0, root)
    assert len(higher.all) == 28 and not higher.by_quota and higher.notice == "", "a container limit that is no lower changes nothing"
    assert "no limit" in cpu.limits({"cpu_limit_pct": 0}, cpus, 28.0, root).notice


def test_the_container_limit_is_read_from_either_cgroup_layout(tmp_path):
    """What it tests: cgroup v2 "cpu.max" and the v1 quota and period files; "max" and -1 mean no limit."""
    v2 = tmp_path / "v2"
    v2.mkdir()
    (v2 / "cpu.max").write_text("2800000 100000\n")
    assert cpu.quota(str(v2)) == 28.0
    (v2 / "cpu.max").write_text("max 100000\n")
    assert cpu.quota(str(v2)) is None
    v1 = tmp_path / "v1"
    (v1 / "cpu").mkdir(parents=True)
    (v1 / "cpu" / "cpu.cfs_quota_us").write_text("250000\n")
    (v1 / "cpu" / "cpu.cfs_period_us").write_text("100000\n")
    assert cpu.quota(str(v1)) == 2.5
    (v1 / "cpu" / "cpu.cfs_quota_us").write_text("-1\n")
    assert cpu.quota(str(v1)) is None
    assert cpu.quota(str(tmp_path / "nothing")) is None


def test_the_settings_accept_a_percentage_and_refuse_nonsense():
    """What it tests: the limit is a setting from 0 to 100, off by default, and the reserve is a hidden one that defaults to 4."""
    assert config.DEFAULTS["cpu_limit_pct"] == 0 and config.DEFAULTS["cpu_scoring_reserve"] == 4
    assert config.clean_setting("cpu_limit_pct", 39) == 39
    for bad in (-1, 101, "half"):
        with pytest.raises((TypeError, ValueError)):
            config.clean_setting("cpu_limit_pct", bad)


needs_two = pytest.mark.skipif(len(cpu.available()) < 2 or not hasattr(os, "sched_setaffinity"), reason="needs two CPUs and Linux")
SHOW = [sys.executable, "-c", "import os; print(sorted(os.sched_getaffinity(0)))"]


@needs_two
def test_a_process_started_for_a_job_runs_only_on_that_jobs_cpus():
    """What it tests: a real child process inherits the job's CPU set, scoring gets the smaller set, and the starting thread is unpinned again."""
    mine = cpu.available()
    limits = cpu.Limits(all=mine[:2], scoring=mine[:1], total=len(mine), percent=50, reserve=1, quota=None, by_quota=False)
    before = os.sched_getaffinity(0)
    with tools.working(tools.Work(limits, "test")):
        assert os.sched_getaffinity(0) == set(mine[:2]), "the job's own thread keeps to the limit too, for work done inside the app"
        assert eval(tools.run(SHOW).stdout) == list(mine[:2])
        proc = tools.spawn(SHOW, scoring=True, stdout=subprocess.PIPE, text=True)
        assert eval(proc.communicate()[0]) == list(mine[:1])
    assert os.sched_getaffinity(0) == before, "the worker thread itself is never left pinned"


@needs_two
def test_work_outside_a_job_follows_the_saved_limit():
    """What it tests: a process started for no job (a folder scan, a start-up test) is held to the limit in the settings."""
    before = tools.configure({"cpu_limit_pct": 0})
    try:
        limits = tools.configure({"cpu_limit_pct": 50, "cpu_scoring_reserve": 0})
        assert eval(tools.run(SHOW).stdout) == list(limits.all) and len(limits.all) == max(1, round(len(cpu.available()) / 2))
        tools.configure({"cpu_limit_pct": 0, "cpu_scoring_reserve": 0})
        assert eval(tools.run(SHOW).stdout) == list(cpu.available())
    finally:
        tools.configure({"cpu_limit_pct": before.percent, "cpu_scoring_reserve": before.reserve})


def test_two_jobs_that_score_at_once_share_the_scoring_threads(tmp_path):
    """What it tests: a verification alone starts as many threads as there are scoring CPUs; with a search scoring beside it, half; never fewer than 2."""
    root, cpus = machine(tmp_path)
    limits = cpu.limits({"cpu_limit_pct": 39, "cpu_scoring_reserve": 8}, cpus, None, root)
    first, second = tools.Work(limits, "verify"), tools.Work(limits, "search")
    with tools.working(first):
        assert tools.scoring_threads() == 20
    busy = subprocess.Popen(["sleep", "30"])
    try:
        second.add(busy, scoring=True)
        with tools.working(first):
            assert tools.scoring_threads() == 10
        with tools.working(second):
            assert tools.scoring_threads() == 20, "a job does not count itself"
    finally:
        busy.kill()
        busy.wait()
    with tools.working(first):
        assert tools.scoring_threads() == 20, "a job whose scoring has ended no longer takes a share"
    tiny = cpu.Limits(all=(0,), scoring=(0,), total=1, percent=0, reserve=0, quota=None, by_quota=False)
    with tools.working(tools.Work(tiny, "one CPU")):
        assert tools.scoring_threads() == 2


def test_a_helper_thread_keeps_its_jobs_limits():
    """What it tests: work handed to another thread through carried() still belongs to the job that handed it over."""
    work, seen = tools.Work(None, "job"), []
    with tools.working(work):
        thread = threading.Thread(target=tools.carried(lambda: seen.append(tools.current())))
        thread.start()
        thread.join()
    plain = threading.Thread(target=lambda: seen.append(tools.current()))
    plain.start()
    plain.join()
    assert seen == [work, None]


def test_four_threads_are_kept_for_an_encode_on_the_gpu_and_eight_for_one_that_uses_the_cpu(tmp_path):
    """What it tests: at 39% of 72 threads scoring has 24 with the default reserve of 4, and 20 while an encode handles its frames on the CPU."""
    root, cpus = machine(tmp_path)
    limits = cpu.limits({"cpu_limit_pct": 39, "cpu_scoring_reserve": config.DEFAULTS["cpu_scoring_reserve"]}, cpus, None, root)
    assert (len(limits.all), len(limits.scoring), len(limits.scoring_tight), limits.reserve) == (28, 24, 20, 4)
    assert limits.public()["reserve"] == 4 and limits.public()["reserve_cpu_encode"] == cpu.ENCODE_CPU_RESERVE == 8
    work = tools.Work(limits, "verify")
    with tools.working(work):
        assert tools.scoring_threads() == 24
        with tools.encoding(on_cpu=False):
            assert tools.scoring_threads() == 24, "frames kept on the GPU: the encode needs no more"
        with tools.encoding(on_cpu=True):
            assert tools.scoring_threads() == 20
            with tools.encoding(on_cpu=True):
                assert tools.scoring_threads() == 20
            assert tools.scoring_threads() == 20, "a second encode ending does not end the first one's reserve"
        assert tools.scoring_threads() == 24, "back to 4 when that encode has ended, also when it failed"
        with pytest.raises(RuntimeError):
            with tools.encoding(on_cpu=True):
                raise RuntimeError("the encode failed")
        assert tools.scoring_threads() == 24


def test_a_larger_reserve_in_the_settings_is_kept_and_a_small_machine_gives_up_a_third_at_most(tmp_path):
    """What it tests: a reserve of 12 is capped at a third of the limit (9 of 28) in both cases; with 4 threads both keep 1; a reserve of 0 still leaves 8 beside a CPU encode."""
    root, cpus = machine(tmp_path)
    twelve = cpu.limits({"cpu_limit_pct": 39, "cpu_scoring_reserve": 12}, cpus, None, root)
    assert (len(twelve.scoring), len(twelve.scoring_tight)) == (19, 19), "capped at a third of 28, which is 9"
    none = cpu.limits({"cpu_limit_pct": 0, "cpu_scoring_reserve": 0}, cpus, None, root)
    assert (len(none.scoring), len(none.scoring_tight)) == (72, 64)
    small = cpu.limits({"cpu_limit_pct": 0, "cpu_scoring_reserve": 4}, cpus[:4], None, root)
    assert (len(small.scoring), len(small.scoring_tight)) == (3, 3)


@needs_two
def test_scoring_started_beside_a_cpu_encode_is_pinned_to_the_smaller_set():
    """What it tests: the CPUs a scoring process is started on follow the reserve in force at that moment."""
    mine = cpu.available()
    limits = cpu.Limits(all=mine, scoring=mine, scoring_tight=mine[:1], total=len(mine), percent=0, reserve=0, quota=None, by_quota=False)
    with tools.working(tools.Work(limits, "search")):
        with tools.encoding(on_cpu=True):
            proc = tools.spawn(SHOW, scoring=True, stdout=subprocess.PIPE, text=True)
            assert eval(proc.communicate()[0]) == list(mine[:1])
        proc = tools.spawn(SHOW, scoring=True, stdout=subprocess.PIPE, text=True)
        assert eval(proc.communicate()[0]) == list(mine)


def test_an_encode_knows_whether_its_frames_stay_on_the_gpu():
    """What it tests: only an NVIDIA encode of a file whose bit depth passed the self-test keeps its frames on the GPU; everything else uses the CPU for them."""
    from vc.encoders import Candidate, frames_on_gpu
    from vc.probe import MediaInfo
    on = MediaInfo(path="a.mkv", size=1, duration=1, container="matroska", gpu_decode=True, gpu_frames=True)
    off = MediaInfo(path="a.mkv", size=1, duration=1, container="matroska", gpu_decode=True, gpu_frames=False)
    nvenc, x265 = Candidate("hevc_nvenc", "p5"), Candidate("libx265", "medium")
    assert frames_on_gpu(nvenc, on) and not frames_on_gpu(nvenc, off) and not frames_on_gpu(x265, on)
