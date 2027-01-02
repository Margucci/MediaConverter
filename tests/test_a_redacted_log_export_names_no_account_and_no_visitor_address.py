"""A redacted log export names no account and no visitor address.

What is tested: the redacted log export coded file and folder names, but its log still showed who
signed in and from which address, who changed a setting, and what was typed as the user name at a
failed sign-in (where a password typed into the wrong box lands). Now the log of a redacted export
shows "(user)" in place of an account's name and "(address)" in place of a visitor's address, and
the typed text is gone. The lines themselves stay, with what was done and to which job, since the
export is read to follow what happened. A number after "by" stays (the export is read for its
figures), a tool's own output keeps its words after "by", and an account that was deleted is still
covered from its own lines in the log. The unredacted export is the control: it still shows the
names. The other redacted exports (Issues, Test bench results) hold no account at all.
Every name is made up. What each test checks is stated in its first line.
"""
import io
import json
import zipfile

from fastapi.testclient import TestClient

from conftest import ADMIN_NAME, sign_in
from test_auth import member
from vc import about, api, log
from vc.redact import ADDRESS, USER, Accounts

PREFIX = "2027-01-02 01:51:25+0000 INFO    "


def bundle(c, query=""):
    z = zipfile.ZipFile(io.BytesIO(c.get("/api/export/logs" + query).content))
    return {name: z.read(name).decode() for name in z.namelist()}


def said(accounts, message, record=True):
    return accounts.line(PREFIX + message if record else message, record)[len(PREFIX) if record else 0:]


def test_the_redacted_log_export_shows_no_account_name_no_address_and_nothing_typed_at_a_failed_sign_in(client):
    """What it tests: after a sign-in, a failed sign-in with text typed as the name, a new and a deleted account and changes by two accounts, the redacted export holds none of the names, addresses or typed text in any file, keeps the lines, and the full export still shows them."""
    c, media = client
    member(c, "zqxhelper", "operator")
    member(c, "zqxgone", "viewer")
    assert sign_in(TestClient(c.app), "zqxtyped secret words", "wrong").status_code == 401
    assert c.put("/api/settings", json={"vmaf_target": 94}).status_code == 200
    users = c.get("/api/users").json()
    gone = next(u for u in (users if isinstance(users, list) else users["users"]) if u["username"] == "zqxgone")
    assert c.delete(f"/api/users/{gone['id']}").status_code == 200
    log.log.info("Job 7 moved to the top of the queue by zqxgone")
    log.log.info("A request from 203.0.113.7 and from 2001:db8::17 was seen")
    log.log.info("Sample 3 of job 7: quality raised by 0.5 after 2 rounds")
    log.log.error("Job 7: ffmpeg failed\n  encoder         : written by Lavc61.19.100\n  zqxhelper was here")
    admin = ADMIN_NAME

    full = "\n".join(bundle(c).values())
    assert all(word in full for word in ("zqxhelper", "zqxgone", "zqxtyped secret words", "203.0.113.7", f"by {admin}")), "the control: the full export names them"

    files = bundle(c, "?redact=1")
    text = "\n".join(files.values())
    for word in ("zqxhelper", "zqxgone", "zqxtyped", "secret words", "203.0.113.7", "2001:db8::17", "testclient"):
        assert word not in text, (word, [line for line in text.split("\n") if word in line][:3])
    assert admin not in files["logs/" + log.FILE_NAME] or len(admin) < 3
    record = files["logs/" + log.FILE_NAME]
    for kept in (f"Settings changed by {USER}: vmaf_target=94", f"Sign-in failed for {USER} from {ADDRESS}", f"User deleted: {USER} by {USER}",
                 f"Job 7 moved to the top of the queue by {USER}", f"A request from {ADDRESS} and from {ADDRESS} was seen",
                 "quality raised by 0.5 after 2 rounds", "written by Lavc61.19.100", f"  {USER} was here"):
        assert kept in record, kept
    assert "(user)" in files["README.txt"] and "(address)" in files["README.txt"], "the export's own note says what stands in their place"


def test_the_lines_about_accounts_lose_the_name_at_its_place():
    """What it tests: each line the program writes about signing in and about an account, with an account the pass was never told of: the name and the address go, the rest of the line stays."""
    cases = [
        ("Signed in: stranger (admin) from 198.51.100.4", f"Signed in: {USER} (admin) from {ADDRESS}"),
        ("Signed out: stranger", f"Signed out: {USER}"),
        ("Sign-in failed for 'a b from c' from 198.51.100.4", f"Sign-in failed for {USER} from {ADDRESS}"),
        ('Sign-in failed for "it\'s me" from 2001:db8::1', f"Sign-in failed for {USER} from {ADDRESS}"),
        ('Account set up: "username" is now stranger (admin)', f'Account set up: "{USER}" is now {USER} (admin)'),
        ("Password changed: stranger", f"Password changed: {USER}"),
        ("User created: stranger (viewer) by q", f"User created: {USER} (viewer) by {USER}"),
        ("User changed: stranger (operator, new password) by q", f"User changed: {USER} (operator, new password) by {USER}"),
        ("User deleted: stranger by q", f"User deleted: {USER} by {USER}"),
        ("Settings changed by q: paused=true", f"Settings changed by {USER}: paused=true"),
        ('Storage: q deleted "/[0a1b2c3d]" on request (1 file(s), 2 bytes)', f'Storage: {USER} deleted "/[0a1b2c3d]" on request (1 file(s), 2 bytes)'),
        ("Job 12: q downloads the original", f"Job 12: {USER} downloads the original"),
    ]
    for message, expected in cases:
        assert said(Accounts([]), message) == expected, message


def test_a_deleted_account_is_known_from_its_own_lines_in_the_lines_that_follow():
    """What it tests: a name read on a sign-in or account line is replaced on later lines too, also where no "by" stands before it, though no present account has it."""
    accounts = Accounts(["keeper"])
    assert said(accounts, "Note for oldhand: nothing") == "Note for oldhand: nothing", "unknown so far"
    said(accounts, "Signed in: oldhand (operator) from 198.51.100.4")
    assert said(accounts, "Note for oldhand: nothing") == f"Note for {USER}: nothing"
    assert said(accounts, "  oldhand wrote this", record=False) == f"  {USER} wrote this"


def test_figures_and_a_tools_own_words_stay_readable():
    """What it tests: a number after "by" stays, the program's own words after "by" stay, a tool's output line keeps its words after "by", and times of day and version numbers are not taken for addresses."""
    accounts = Accounts(["keeper"])
    for message in ("CQ raised by 2 to 27", "bitrate lowered by 12.5% to 4,100 kb/s", "scored by libvmaf in 12.4 s", "kept by the minimum saving",
                    "at 00:01:02.50 the picture is held for 1.5 s", "ffmpeg version 7.1.1 with libvmaf 3.0.0"):
        assert said(accounts, message) == message, message
    assert said(accounts, "  encoder         : made by SomeTool 1.2", record=False) == "  encoder         : made by SomeTool 1.2"
    assert said(Accounts(["12"]), "Issues dismissed by 12: 3") == f"Issues dismissed by {USER}: 3", "a number that is an account's name still goes"
    assert said(Accounts([], numbers=False), "CQ raised by 2 to 27") == f"CQ raised by {USER} to 27", "the stricter pass of the monitoring keeps no number there"


def test_the_other_redacted_exports_hold_no_account(client):
    """What it tests: the redacted Issues list and the redacted Test bench results name no account after accounts acted on the queue; they hold files' records only."""
    c, media = client
    member(c, "zqxhelper", "operator")
    assert c.put("/api/settings", json={"vmaf_target": 94}).status_code == 200
    admin = ADMIN_NAME
    for url in ("/api/issues/export?redact=1", "/api/tests/export?redact=1"):
        res = c.get(url)
        assert res.status_code == 200, url
        assert "zqxhelper" not in res.text and (len(admin) < 3 or f'"{admin}"' not in res.text), url


def test_the_note_in_a_redacted_export_says_what_stands_for_accounts_and_addresses():
    """What it tests: the README of a redacted export names the two stand-ins, so a reader knows what "(user)" is."""
    assert USER in about.REDACTED_NOTE and ADDRESS in about.REDACTED_NOTE and "failed sign-in" in about.REDACTED_NOTE
    assert json.dumps(about.REDACTED_NOTE)
