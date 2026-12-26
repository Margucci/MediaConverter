"""Statistics by library folder.

What is tested: every finished conversion and health check is stored with its file's path, so the
Statistics page can narrow its figures to one library folder and show the space saved per folder;
a database written before 0.11.0, whose results have no path, is upgraded when it is opened and its
results still count, under the folder that was queued. No ffmpeg is needed; every figure is made up.
"""
import sqlite3
import time

import pytest

from vc import config, learn


@pytest.fixture()
def db(tmp_path, monkeypatch):
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    return Database()


ROOT = "/media"


def outcome(db, path, saved, status="done", root=ROOT, kind="convert", category=""):
    db.add_outcome(finished=time.time(), kind=kind, status=status, category=category, root=root, path=path, src_codec="h264", width=1920, height=1080,
                   hdr="sdr", content="live_action", duration=1500, source_size=1000, output_size=1000 - saved if status == "done" else 0)


def test_the_figures_narrow_to_one_folder_and_the_folders_are_always_all_listed(db):
    outcome(db, f"{ROOT}/Shows/a/Episode 01.mkv", 400)
    outcome(db, f"{ROOT}/Shows/a/Episode 02.mkv", 300)
    outcome(db, f"{ROOT}/Shows/a/Episode 03.mkv", 0, status="skipped", category="Saving below the minimum")
    outcome(db, f"{ROOT}/Films/Night Train.mkv", 600)
    outcome(db, f"{ROOT}/Films/Night Train.mkv", 0, kind="check", category="healthy")
    whole = learn.statistics(db, roots=[ROOT])
    assert whole["totals"]["converted"] == 3 and whole["totals"]["saved_bytes"] == 1300 and whole["folder"] == ""
    assert {r["name"]: (r["converted"], r["kept"], r["saved_bytes"]) for r in whole["by_folder"]} == {f"{ROOT}/Shows": (2, 1, 700), f"{ROOT}/Films": (1, 0, 600)}
    shows = learn.statistics(db, folder=f"{ROOT}/Shows", roots=[ROOT])
    assert shows["totals"]["converted"] == 2 and shows["totals"]["kept"] == 1 and shows["totals"]["saved_bytes"] == 700
    assert shows["by_folder"] == whole["by_folder"], "the bars per folder do not follow the chosen folder"
    assert shows["reasons"] == [{"status": "skipped", "category": "Saving below the minimum", "files": 1}] and shows["health"]["checked"] == 0
    films = learn.statistics(db, folder=f"{ROOT}/Films", roots=[ROOT])
    assert films["totals"]["saved_bytes"] == 600 and films["health"]["verdicts"] == [{"verdict": "healthy", "files": 1}]
    assert learn.statistics(db, folder=f"{ROOT}/Film", roots=[ROOT])["totals"]["processed"] == 0, "a name that only begins the same is another folder"


def test_a_database_from_before_the_path_column_is_upgraded_and_its_results_still_count(tmp_path, monkeypatch):
    from vc.db import Database
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path))
    first = Database()
    outcome(first, "", 250, root=f"{ROOT}/Shows")           # as written before 0.11.0: only the queued folder is known
    outcome(first, "", 100, root=ROOT)
    first._conn.close()
    raw = sqlite3.connect(first.path)
    raw.execute("DROP INDEX IF EXISTS outcomes_path")       # the index on that column came with 0.12.0
    raw.execute("ALTER TABLE outcomes DROP COLUMN path")    # what an installation of 0.10.0 has on disk
    raw.commit()
    assert "path" not in {r[1] for r in raw.execute("PRAGMA table_info(outcomes)")}
    raw.close()

    db = Database()
    assert "path" in {r["name"] for r in db._conn.execute("PRAGMA table_info(outcomes)")}
    whole = learn.statistics(db, roots=[ROOT])
    assert whole["totals"]["converted"] == 2 and whole["totals"]["saved_bytes"] == 350
    assert {r["name"]: r["saved_bytes"] for r in whole["by_folder"]} == {f"{ROOT}/Shows": 250, ROOT: 100}
    assert learn.statistics(db, folder=f"{ROOT}/Shows", roots=[ROOT])["totals"]["saved_bytes"] == 250, "an old result counts for the folder it was queued from"
    outcome(db, f"{ROOT}/Shows/a/Episode 01.mkv", 400)       # and new results are stored with their path
    assert learn.statistics(db, folder=f"{ROOT}/Shows/a", roots=[ROOT])["totals"]["saved_bytes"] == 400
