"""Add selected with a file that is gone: the rest is still queued (POST /api/jobs, POST /api/checks).

What is tested: a ticked file that was renamed, moved or deleted since the list was shown is
left out, every other ticked file is queued, and the answer and the log say how many were left
out. Before, the request stopped at the first missing file and queued nothing after it. A path
outside the media folders still refuses the whole request, and then nothing is queued.
"""
from vc import api, log


def test_a_missing_file_is_left_out_and_the_others_are_queued(client):
    c, media = client
    names = [f"Episode {n:02d}.mp4" for n in range(1, 9)]
    for name in names:
        (media / "Night Train" / name).write_bytes(b"v" * 100)
    (media / "Night Train" / "Episode 02.mp4").rename(media / "Night Train" / "Episode 02.mkv")   # converted since the list was shown
    (media / "Night Train" / "Episode 05.mp4").unlink()
    paths = [str(media / "Night Train" / name) for name in names]
    added = c.post("/api/jobs", json={"paths": paths})
    assert added.status_code == 200 and added.json() == {"found": 6, "added": 6, "missing": 2, "processed": 0}
    queued = sorted(j["path"] for j in c.get("/api/jobs").json())
    assert queued == [p for p in paths if "02" not in p and "05" not in p]
    text = "\n".join(open(f, errors="replace").read() for f in log.files())
    assert "6 of 6 files added from 8 path(s); 2 path(s) left out because they are no longer there" in text
    checks = c.post("/api/checks", json={"paths": paths})
    assert checks.status_code == 200 and checks.json() == {"found": 6, "added": 0, "missing": 2}, "the same files, already in the queue"


def test_a_path_outside_the_media_folders_refuses_the_whole_request(client, tmp_path):
    c, media = client
    inside = media / "Night Train" / "Episode 01.mp4"
    inside.write_bytes(b"v" * 100)
    outside = tmp_path / "elsewhere.mp4"
    outside.write_bytes(b"v" * 100)
    assert c.post("/api/jobs", json={"paths": [str(inside), str(outside)]}).status_code == 400
    assert c.get("/api/jobs").json() == [] and api.db.count_jobs(["queued"]) == 0
