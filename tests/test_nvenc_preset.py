"""The NVIDIA encoder preset: p5 by default since 0.7.0, with p7 as the other choice (p6 was removed in 0.14.0 and reads as p5).

What is tested: the default is p5 in the settings and in the encoder arguments; a stored choice
survives and reaches the arguments; only the preset differs between two choices; CPU encoders
are not touched; every NVIDIA search result records its preset; the retired look-ahead setting
is still accepted from an older settings file. No encoder is run.
"""
from vc import config
from vc.encoders import NVENC_PRESET, candidates, video_args
from vc.probe import MediaInfo
from vc.quality import SearchResult


def info(width, height, fps):
    return MediaInfo(path="x.mkv", size=10**9, duration=600.0, container="matroska", v_index=0, codec="h264", width=width, height=height, fps=fps)


def option(args, name):
    return args[args.index(name) + 1]


def arguments(preset=""):
    return video_args(candidates("hevc_nvenc", "fast", False, preset)[0], 23, info(1920, 1080, 24)).codec


def test_p5_is_the_default_everywhere():
    assert (NVENC_PRESET, config.DEFAULTS["nvenc_preset"]) == ("p5", "p5")
    assert option(arguments(), "-preset") == "p5" and option(arguments("p5"), "-preset") == "p5"


def test_a_chosen_preset_changes_the_preset_and_nothing_else():
    for chosen in ("p7",):
        assert option(arguments(chosen), "-preset") == chosen
        assert [a for a in arguments(chosen) if a != chosen] == [a for a in arguments() if a != "p5"]
    assert option(video_args(candidates("av1_nvenc", "fast", False, "p7")[0], 30, info(1920, 1080, 24)).codec, "-preset") == "p7"


def test_cpu_encoders_keep_their_own_presets():
    assert candidates("libx265", "fast", False, "p7")[0].preset == ""
    assert option(video_args(candidates("libx265", "fast", False, "p7")[0], 21, info(1920, 1080, 24)).codec, "-preset") == "slow"


def test_every_nvidia_search_result_names_its_preset():
    assert SearchResult(candidates("hevc_nvenc", "fast", False)[0], None, None, 0, []).to_dict()["preset"] == "p5"
    assert SearchResult(candidates("hevc_nvenc", "fast", False, "p7")[0], None, None, 0, []).to_dict()["preset"] == "p7"
    assert "preset" not in SearchResult(candidates("libx265", "fast", False)[0], None, None, 0, []).to_dict()


def test_the_setting_is_one_of_two_and_a_stored_choice_is_kept(client):
    """What it tests: p7 is stored and read back, p4 is refused, and p6 (removed in 0.14.0) is taken as p5 whether sent or already stored."""
    c, _ = client
    from vc import api
    assert c.get("/api/settings").json()["nvenc_preset"] == "p5"
    assert c.put("/api/settings", json={"nvenc_preset": "p7"}).status_code == 200
    assert c.get("/api/settings").json()["nvenc_preset"] == "p7"
    assert c.put("/api/settings", json={"nvenc_preset": "p4"}).status_code == 400
    assert c.put("/api/settings", json={"nvenc_preset": "p6"}).status_code == 200
    assert c.get("/api/settings").json()["nvenc_preset"] == "p5"
    api.db._exec("UPDATE settings SET value='\"p6\"' WHERE key='nvenc_preset'")   # as an earlier version stored it
    assert c.get("/api/settings").json()["nvenc_preset"] == "p5"


def test_an_older_settings_file_with_retired_settings_still_imports(client):
    """What it tests: names this version no longer has are reported as unknown and the rest of the file is applied."""
    c, _ = client
    from vc import api
    exported = c.get("/api/export/settings").json()
    retired = {"lookahead": False, "sample_method": "separate", "half_steps": False, "hdr_sources": "convert", "dynamic_hdr": "carry"}
    assert not set(retired) & set(exported["settings"]), "retired settings are no longer exported"
    exported["settings"].update(retired, nvenc_preset="p6")
    plan = c.post("/api/import/settings", json={"data": exported, "apply": False}).json()
    assert sorted(plan["unknown"]) == sorted(retired)
    assert c.post("/api/import/settings", json={"data": exported, "apply": True}).status_code == 200
    assert api.db.settings()["nvenc_preset"] == "p5" and not set(retired) & set(api.db.settings())   # p6 reads as p5 since 0.14.0
