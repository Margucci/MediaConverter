"""The Library page of 0.14.0: three views, one bar of actions, and what the app knows of each file.

What is tested: a folder's answer carries each file's status, codec and resolution and the watch folders, looked
up by path, and the lookup stays quick for a folder of a library of 28,000 files (measured here on made-up rows:
about 2 ms; the limit below is generous for a slow test machine); a queue request says how many files were left
out because they were processed before, so the page asks "Include files already processed?" only then; the
buttons act on the ticked rows or on the open folder and say which; the row's button reads "Details"; the
storage view keeps "Delete selected"; Watch folders is the view "Watched folders".
"""
import os
import time

from vc import api

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()


def part(start: str, end: str) -> str:
    return PAGE[PAGE.index(start):PAGE.index(end)]


def test_a_folder_lists_status_codec_and_resolution_per_file(client):
    c, media = client
    folder = media / "Night Train"   # the fixture's own folder
    names = ["Episode 01.mkv", "Episode 02.mkv", "Episode 03.mkv", "Episode 04.mkv"]
    for name in names:
        (folder / name).write_bytes(b"v" * 300)
    p = [str(folder / n) for n in names]
    api.db.catalog_put([{"path": p[0], "size": 300, "mtime": 1.0, "traits": {"codec": "H.264", "resolution": "1080p"}, "facts": {}},
                        {"path": p[1], "size": 300, "mtime": 1.0, "traits": {"codec": "HEVC", "resolution": "2160p"}, "facts": {}},
                        {"path": p[2], "size": 300, "mtime": 1.0, "traits": {"codec": "HEVC", "resolution": "720p"}, "facts": {}}])
    api.db.ledger_put(p[1], "kept", "Saving below the minimum", "0.14.0")
    api.db.ledger_put(p[2], "converted", "", "0.14.0")
    assert c.post("/api/jobs", json={"paths": [p[0]]}).json()["added"] == 1
    assert c.post("/api/watch", json={"path": str(folder), "interval_minutes": 45}).status_code == 200
    found = c.get("/api/browse", params={"path": str(folder)}).json()
    rows = {e["name"]: (e["status"], e["codec"], e["resolution"]) for e in found["entries"]}
    assert rows == {"Episode 01.mkv": ("waiting", "H.264", "1080p"), "Episode 02.mkv": ("kept", "HEVC", "2160p"),
                    "Episode 03.mkv": ("converted", "HEVC", "720p"), "Episode 04.mkv": ("new", "", "")}, "a file the scan has not read yet has no codec or resolution"
    assert [(w["path"], w["interval_minutes"], w["enabled"]) for w in found["watches"]] == [(str(folder), 45, True)]
    above = c.get("/api/browse", params={"path": str(media)}).json()
    assert [e for e in above["entries"] if e["dir"]][0].get("status") is None, "folders carry none of the three"


def test_the_lookup_follows_the_folder_not_the_library(fresh):
    db = api.db
    rows = [{"path": f"/media/Shows/Title {n // 400:03d}/Episode {n % 400:03d}.mkv", "size": 10 ** 9, "mtime": 1.0,
             "traits": {"codec": "HEVC", "resolution": "1080p"}, "facts": {}} for n in range(28000)]
    db.catalog_put(rows)
    folder = [r["path"] for r in rows[4000:4400]]
    db.folder_states(folder)
    began = time.perf_counter()
    known = db.folder_states(folder)
    took = time.perf_counter() - began
    assert len(known) == 400 and known[folder[0]]["traits"]["codec"] == "HEVC"
    assert took < 0.5, f"a folder of 400 files took {took * 1000:.0f} ms in a library of 28,000"
    assert db.folder_states([]) == {}


def test_a_queue_request_counts_the_files_processed_before(client):
    c, media = client
    a, b, d = (media / f"Harbour Lights {n}.mkv" for n in (1, 2, 3))
    for film in (a, b, d):
        film.write_bytes(b"v" * 400)
    api.db.ledger_put(str(a), "kept", "Saving below the minimum", "0.14.0")   # looked at before, and unchanged since
    first = c.post("/api/jobs", json={"paths": [str(media)], "force": False}).json()
    assert (first["found"], first["added"], first["processed"]) == (3, 2, 1)
    again = c.post("/api/jobs", json={"paths": [str(media)], "force": False}).json()
    assert (again["added"], again["processed"]) == (0, 1), "files already in the queue are not counted as processed"
    forced = c.post("/api/jobs", json={"paths": [str(media)], "force": True}).json()
    assert (forced["added"], forced["processed"]) == (1, 0)


def test_the_buttons_act_on_ticked_rows_or_the_open_folder_and_say_which():
    assert "const libTarget = () => (state.selected.size ? [...state.selected] : state.browse ? [state.browse.path] : []);" in PAGE
    sync = part("function libSync() {", "// What the app knows of a library file")
    assert 'const n = state.selected.size, of = n ? `${n} selected` : "this folder";' in sync
    assert 'set("lib-convert", `Convert ${of}`);' in sync and 'set("lib-check", `Health check ${of} ▾`);' in sync
    page = part("function viewLibrary() {", "// ---------- watched folders (a view of the Library) ----------")
    assert 'onclick: () => convertPaths(libTarget()) }, "Convert this folder")' in page
    for label in ("Quick: read every packet", "Thorough: decode everything", "Quick, and repair timestamp faults", "Thorough, and repair timestamp faults"):
        assert f'"{label}"' in page
    assert '"Stop watching this folder")' in page and '"Watch this folder")' in page
    assert '["Name", "Status", "Codec", "Resolution", "Size", ""]' in page
    assert 'id: "delsel", class: "danger"' in page, "storage keeps Delete selected"
    assert 'profileDialog(true)' in page and "devMode() ? h(\"button\", { need: \"admin\"" in page, "Import list stays behind Development mode"
    assert 'id: "force"' not in PAGE and "checkDepth" not in PAGE, "the standing tick box and the depth box are gone"


def test_include_processed_files_is_asked_only_when_there_are_some():
    convert = part("const convertPaths = guard(async (paths) => {", "const checkPaths = guard(")
    assert 'await api("/jobs", "POST", { paths, force: false });' in convert
    assert "if (r.processed && confirm(" in convert and "Include files already processed?" in convert
    assert 'await api("/jobs", "POST", { paths, force: true });' in convert


def test_the_row_button_reads_details_and_watch_folders_is_a_view():
    rows = part("function libRows(b) {", "// The Library has three views")
    assert 'onclick: () => analyze(e.path) }, "Details")' in rows and '"Analyze")' not in PAGE
    assert 'if (state.libraryView === "watched") return viewWatch();' in PAGE
    watched = part("function viewWatch() {", "// ---------- sign-in and accounts ----------")
    assert '["Folder", "Scan every", "Enabled", "Last scan", ""]' in watched and 'libraryViews("watched")' in watched
