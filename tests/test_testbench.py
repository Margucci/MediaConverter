"""Test bench selection: the scan that is kept, the preview, and the set that is queued."""


def test_test_bench_scan_is_kept_and_the_set_follows_the_plan(client, monkeypatch):
    """What it tests: a Test bench scan reads each file once, the preview and the queued set match, HDR is left out."""
    import random
    from vc import api, testbench
    from vc.probe import AudioStream, MediaInfo
    client, media = client
    rng = random.Random(3)
    made = {}
    for n in range(60):
        path = media / ("Shows" if n % 2 else "Films") / f"file{n}.{'mp4' if n % 5 == 0 else 'mkv'}"
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"x" * (100 + n))
        made[str(path)] = MediaInfo(path=str(path), size=100 + n, duration=1500.0, container="matroska", codec=rng.choice(["h264", "hevc", "mpeg4"]),
                                    width=1920, height=1080, fps=23.976, video_bitrate=rng.choice([2, 9, 20]) * 10**6,
                                    hdr="hdr10" if n % 10 == 3 else "sdr", interlaced=n == 8,
                                    audio=[AudioStream(1, rng.choice(["aac", "flac"]), "", 2, "stereo", 48000, 0, "eng", "")])
    reads = []

    def fake_probe(path):
        reads.append(path)
        if path.endswith("file7.mkv"):
            raise RuntimeError("damaged")
        return made[path]
    monkeypatch.setattr(testbench, "probe", fake_probe)

    assert client.post("/api/tests/select", json={"count": 5}).status_code == 409, "nothing scanned yet"
    assert client.post("/api/tests/plan", json={"count": 5}).json()["files"] == 0
    testbench.scan(api.db, [str(media)])
    assert len(reads) == 60 and testbench.state()["scanned_at"]
    testbench.scan(api.db, [str(media)])
    assert len(reads) == 60, "an unchanged file is not read again"
    (media / "Films" / "file2.mkv").write_bytes(b"y" * 999)
    (media / "Films" / "file4.mkv").unlink()
    testbench.scan(api.db, [str(media)])
    assert len(reads) == 61, "only the changed file is read"

    body = {"count": 20, "full_share": 25, "options": {"codec": "hevc"}}
    plan = client.post("/api/tests/plan", json=body).json()
    assert plan["files"] == 59 and plan["left_out"]["HDR"] == 6 and plan["left_out"]["interlaced"] == 1 and plan["left_out"]["could not be read"] == 1
    assert plan["usable"] == 59 - 8 and plan["picked"] == 20 and plan["full"] == 5 and "selection" not in plan
    assert plan["covered"] == min(20, len(plan["combinations"])) and sum(c["picked"] for c in plan["combinations"]) == 20
    assert all("HDR" not in c["combination"] for c in plan["combinations"])
    assert [t["key"] for t in plan["traits"] if t["in_combination"]] == list(testbench.COMBINATION)
    one = client.post("/api/tests/plan", json={**body, "paths": [str(media / "Shows")]}).json()
    assert one["files"] == 30, "only the chosen folder counts"

    done = client.post("/api/tests/select", json={**body, "seed": plan["seed"]}).json()
    assert done["queued"] == 20 and done["combinations"] == plan["combinations"], "what was previewed is what is queued"
    jobs = client.get("/api/tests").json()["jobs"]
    assert len(jobs) == 20 and sum(j["options"]["test_depth"] == "full" for j in jobs) == 5
    assert all(j["options"]["test_traits"]["range"] == "SDR" and j["options"]["test_group"] for j in jobs)
    assert len({j["options"]["test_group"] for j in jobs if j["options"]["test_depth"] == "full"}) == 5, "full depth is spread over combinations"
    export = client.get("/api/tests/export").json()
    assert export["coverage"]["queued"] == 20 and "selection" not in export["coverage"]
    assert client.post("/api/tests/plan", json={"count": 5, "full_share": 140}).status_code == 400
    assert client.post("/api/tests/plan", json={"count": 5, "options": {"codec": "h266"}}).status_code == 400
    assert client.post("/api/tests/scan", json={"paths": ["/etc"]}).status_code == 400, "outside the media folders"
    # The redacted export can be shared: no file or folder name is left in it, and every test is still told apart.
    redacted = client.get("/api/tests/export?redact=true")
    assert redacted.json()["redacted"] is True and len({t["path"] for t in redacted.json()["tests"]}) == 20
    for name in ("Films", "Shows", "file1", str(media)):
        assert name not in redacted.text, name
    assert "Films" in client.get("/api/tests/export").text
