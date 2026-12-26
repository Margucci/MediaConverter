"""Dismissing the standing warning "Originals are deleted, not kept" (0.13.1).

What is tested: an Admin can acknowledge the warning while originals are deleted (replace mode
with no backup folder) and the server remembers who did and when, so it holds for every
browser; it is refused when originals are not being deleted; an operator or a viewer cannot
dismiss it; the acknowledgement ends by itself when a backup folder is set or replace mode is
left, so the warning stands again the next time deletion is turned on; a factory reset drops
it; the confirmation asked when a save turns deletion on is not affected; the page hides the
warning only while the acknowledgement stands and offers the button to Admins.
"""
import os

from vc import api

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
ACK = "/api/settings/acknowledge-no-backup"


def ack(c):
    return c.get("/api/status").json()["no_backup_ack"]


def deleting(c):
    saved = c.put("/api/settings", json={"output_mode": "replace", "backup_dir": "", "confirm_no_backup": True})
    assert saved.status_code == 200, saved.text


def test_an_admin_dismisses_the_warning_and_the_server_remembers_it(client):
    c, media = client
    deleting(c)
    assert ack(c) is None, "nobody has acknowledged it yet: the warning shows"
    done = c.post(ACK)
    assert done.status_code == 200 and done.json()["no_backup_ack"]["by"] == ack(c)["by"]
    assert ack(c)["at"] > 0 and api.db.meta("no_backup_ack")["by"] == ack(c)["by"], "kept in the database, not in one browser"
    assert c.get("/api/status").json()["settings"]["output_mode"] == "replace", "nothing about the files' handling changed"


def test_there_is_nothing_to_acknowledge_while_originals_are_kept(client, stored):
    c, media, backup = stored      # replace mode with a backup folder
    assert c.post(ACK).status_code == 409 and ack(c) is None
    c.put("/api/settings", json={"output_mode": "directory"})
    assert c.post(ACK).status_code == 409 and api.db.meta("no_backup_ack") is None


def test_only_an_admin_may_dismiss_it(client):
    c, media = client
    deleting(c)
    from test_auth import member
    for who in (member(c, "watcher", "viewer"), member(c, "runner", "operator")):
        assert who.post(ACK).status_code == 403
    assert ack(c) is None


def test_it_ends_when_a_backup_folder_is_set_and_the_warning_stands_again_afterwards(client, tmp_path):
    c, media = client
    deleting(c)
    assert c.post(ACK).status_code == 200
    assert c.put("/api/settings", json={"vmaf_target": 95}).status_code == 200
    assert ack(c) is not None, "another setting does not bring the warning back"
    backup = tmp_path / "store" / "originals"
    backup.mkdir(parents=True)
    assert c.put("/api/settings", json={"backup_dir": str(backup)}).status_code == 200
    assert api.db.meta("no_backup_ack") is None and ack(c) is None
    assert c.put("/api/settings", json={"backup_dir": ""}).status_code == 409, "turning deletion on again still asks"
    assert c.put("/api/settings", json={"backup_dir": "", "confirm_no_backup": True}).status_code == 200
    assert ack(c) is None, "and the warning is shown again until it is dismissed again"


def test_it_ends_when_replace_mode_is_left(client, tmp_path):
    c, media = client
    deleting(c)
    assert c.post(ACK).status_code == 200
    out = tmp_path / "store"
    out.mkdir()
    left = c.put("/api/settings", json={"output_mode": "directory", "output_dir": str(out)})   # the output folder must exist to be chosen
    assert left.status_code == 200, left.text
    assert api.db.meta("no_backup_ack") is None
    deleting(c)
    assert ack(c) is None


def test_a_factory_reset_drops_it(client):
    c, media = client
    deleting(c)
    assert c.post(ACK).status_code == 200
    assert c.post("/api/factory-reset", json={"confirm": "RESET", "keep_accounts": True, "keep_learned": True}).status_code == 200
    assert api.db.meta("no_backup_ack") is None


def test_the_page_hides_the_warning_only_while_the_acknowledgement_stands():
    notices = PAGE[PAGE.index("function queueNotices(st) {"):PAGE.index("if (st.low_space) {")]
    assert 's.output_mode === "replace" && !String(s.backup_dir || "").trim() && !st.no_backup_ack' in notices
    assert 'need: "admin", id: "ack-no-backup"' in notices and '"I understand, dismiss"' in notices
    assert 'api("/settings/acknowledge-no-backup", "POST")' in notices
    assert 'href: "#settings/common"' in notices, "the link leads to the page that holds the backup folder"
