"""Reading the processor temperature from the host's sensor files.

The sensor folders are stand-ins made by the test, so no real hardware is involved.
What each test checks is stated in its first line.
"""
import pytest

from vc import telemetry


def chip(root, number, name, readings):
    """A sensor chip folder: readings are (index, label or None, millidegrees)."""
    folder = root / f"hwmon{number}"
    folder.mkdir(parents=True)
    (folder / "name").write_text(name + "\n")
    for index, label, value in readings:
        (folder / f"temp{index}_input").write_text(f"{value}\n")
        if label is not None:
            (folder / f"temp{index}_label").write_text(label + "\n")


@pytest.fixture()
def sensors(tmp_path, monkeypatch):
    monkeypatch.setattr(telemetry, "HWMON", str(tmp_path / "hwmon"))
    monkeypatch.setattr(telemetry, "THERMAL", str(tmp_path / "thermal"))
    return tmp_path


def test_the_package_reading_is_used_on_an_intel_processor(sensors):
    """What it tests: where the sensor labels the whole processor, that reading is taken, not a hotter single core."""
    chip(sensors / "hwmon", 0, "nvme", [(1, "Composite", 38850)])
    chip(sensors / "hwmon", 1, "coretemp", [(1, "Package id 0", 52000), (2, "Core 0", 49000), (3, "Core 1", 56000)])
    assert telemetry.cpu_temperature() == 52.0


def test_the_control_reading_is_used_on_an_amd_processor(sensors):
    """What it tests: AMD's Tctl reading is recognised."""
    chip(sensors / "hwmon", 0, "k10temp", [(1, "Tctl", 61375), (3, "Tccd1", 48000)])
    assert telemetry.cpu_temperature() == 61.4


def test_the_hottest_core_is_used_when_nothing_is_labelled_as_the_whole_processor(sensors):
    """What it tests: without a package label the highest core reading is shown, and several processors give the hottest."""
    chip(sensors / "hwmon", 0, "coretemp", [(2, "Core 0", 44000), (3, "Core 1", 47000)])
    chip(sensors / "hwmon", 1, "coretemp", [(1, None, 51000)])
    assert telemetry.cpu_temperature() == 51.0


def test_the_kernel_package_zone_is_the_fallback(sensors):
    """What it tests: with no processor sensor chip, the x86 package thermal zone is read."""
    chip(sensors / "hwmon", 0, "acpitz", [(1, None, 27800)])
    zone = sensors / "thermal" / "thermal_zone2"
    zone.mkdir(parents=True)
    (zone / "type").write_text("x86_pkg_temp\n")
    (zone / "temp").write_text("58000\n")
    other = sensors / "thermal" / "thermal_zone0"
    other.mkdir()
    (other / "type").write_text("acpitz\n")
    (other / "temp").write_text("27800\n")
    assert telemetry.cpu_temperature() == 58.0


def test_no_reading_means_none_so_the_row_is_left_out(sensors):
    """What it tests: a host that exposes nothing, or only nonsense values, gives no reading instead of a wrong one."""
    assert telemetry.cpu_temperature() is None
    chip(sensors / "hwmon", 0, "coretemp", [(1, "Package id 0", 0), (2, "Core 0", -5000), (3, "Core 1", 999000)])
    (sensors / "hwmon" / "hwmon0" / "temp4_input").write_text("not a number\n")
    assert telemetry.cpu_temperature() is None
    sample = telemetry.Sampler()._latest
    assert "cpu_temp_c" in sample and sample["cpu_temp_c"] is None
