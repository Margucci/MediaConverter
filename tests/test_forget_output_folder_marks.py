"""The button that clears the "already converted" marks left by output-folder mode.

What is tested: output-folder mode records the untouched source as converted ("output at ..."),
so it is skipped. POST /api/ledger/clear?outcome=copies forgets exactly those records and no
others, the status call carries their number for the button, and only an Admin may clear them.
No ffmpeg is needed. What each test checks is stated in its first line.
"""
from fastapi.testclient import TestClient

from tests.conftest import sign_in


def records(db, media):
    for n in range(1, 5):  # a record is written for a file that exists
        (media / "Night Train" / f"Episode 0{n}.mkv").write_bytes(b"x")
    (media / "Night Train" / "Episode 01.avi").write_bytes(b"x")
    src, out = str(media / "Night Train" / "Episode 01.avi"), str(media / "Night Train" / "Episode 01.mkv")
    db.ledger_put(src, "converted", f"output at {out}", "0.11.0")          # the source that stayed in place
    db.ledger_put(out, "converted", "", "0.11.0")                          # the output itself
    db.ledger_put(str(media / "Night Train" / "Episode 02.mkv"), "converted", "", "0.11.0")   # replaced in place
    db.ledger_put(str(media / "Night Train" / "Episode 03.mkv"), "kept", "output at the edge of what saves space", "0.11.0")
    db.ledger_put(str(media / "Night Train" / "Episode 04.mkv"), "failed", "encoder error", "0.11.0")
    return src


def test_only_the_marks_of_untouched_sources_are_cleared(client):
    """What it tests: one of five records goes; the status call counted it before and counts none after."""
    c, media = client
    from vc import api
    src = records(api.db, media)
    assert c.get("/api/status").json()["ledger_copies"] == 1
    assert c.post("/api/ledger/clear?outcome=copies").json() == {"deleted": 1}
    assert api.db.ledger_row(src) is None
    assert api.db.ledger_stats() == {"converted": 2, "kept": 1, "failed": 1}
    assert c.get("/api/status").json()["ledger_copies"] == 0
    assert c.post("/api/ledger/clear?outcome=nonsense").status_code == 400


def test_only_an_admin_may_clear_them(client):
    """What it tests: an operator is refused and the record stays."""
    c, media = client
    from vc import api
    records(api.db, media)
    assert c.post("/api/users", json={"username": "runner", "password": "temporary pass 1", "role": "operator"}).status_code == 200
    other = TestClient(c.app)
    assert sign_in(other, "runner", "temporary pass 1").status_code == 200
    assert other.post("/api/auth/password", json={"current": "temporary pass 1", "new": "a real password 2"}).status_code == 200
    assert other.post("/api/ledger/clear?outcome=copies").status_code == 403
    assert api.db.ledger_copies() == 1
