"""Every module writes to the app's own log, so its lines reach the log file and the export.

What is tested: the one-time re-check of 0.13.2 logged through a logger of its own name. The app's file and
container handlers sit on the logger "mediaconverter", which hands nothing on, so the line that files were
queued again never reached the log file.
"""
import logging
import re
from pathlib import Path

from vc import config, recheck

SOURCE = Path(__file__).resolve().parent.parent / "vc"


def test_no_module_makes_a_logger_of_its_own():
    """What it tests: the only names passed to logging.getLogger in the app are "mediaconverter" and the servers' own loggers."""
    allowed = {"mediaconverter", "uvicorn", "uvicorn.access", "uvicorn.error"}
    for path in sorted(SOURCE.glob("*.py")):
        for name in re.findall(r"getLogger\(\s*[\"']([^\"']*)[\"']\s*\)", path.read_text()):
            assert name in allowed, f"{path.name} logs to {name!r}"
        assert not re.search(r"getLogger\(\s*__name__\s*\)|getLogger\(\s*\)", path.read_text()), path.name


def test_the_recheck_line_reaches_the_app_log(tmp_path, monkeypatch):
    """What it tests: a re-check that queues a file again writes its warning to the logger the log file hangs on."""
    monkeypatch.setattr(config, "DATA_DIR", str(tmp_path / "cfg"))
    from vc.db import Database
    db = Database()
    film = tmp_path / "Night Train.mkv"
    film.write_bytes(b"x" * 64)
    job_id = db.add_job(str(film), root=str(tmp_path), force=True)
    db.update_job(job_id, status="skipped", message="Source is damaged; original kept",
                  detail={"health": {"verdict": "damaged", "damage": [{"message": "Consider increasing the value for the 'analyzeduration' (0)", "count": 2}]}})
    seen = []
    handler = logging.Handler()
    handler.emit = lambda record: seen.append(record.getMessage())
    logging.getLogger("mediaconverter").addHandler(handler)
    try:
        counts = recheck.run(db)
    finally:
        logging.getLogger("mediaconverter").removeHandler(handler)
    assert counts == {"damaged": 1}
    assert any("queued again" in line for line in seen), seen
