"""Space saved is grouped by watch folder, with "Unwatched" for everything else.

What is tested: the ring "Space saved by folder" has one part for each watch folder, with everything below
it, however many there are. A watch folder inside another counts in the outer one. Conversions of files
outside every watch folder (files added by hand) are one part named "Unwatched". Kept and failed files save
nothing and are not counted. Every name and figure is made up. What each test checks is stated in its
first line.
"""
from vc import learn


def done(path, source, output, status="done"):
    return {"status": status, "path": path, "root": "/media", "source_size": source, "output_size": output}


def test_one_part_per_outermost_watch_folder_and_unwatched_for_the_rest():
    """What it tests: two watch folders and a file outside both give three parts with their own files and bytes; a nested watch folder adds no part."""
    rows = [done("/media/Shows/Night Train/Episode 01.mkv", 1000, 400), done("/media/Shows/Night Train/Episode 02.mkv", 1000, 500),
            done("/media/Films/Harbour Lights.mkv", 5000, 3000), done("/media/Other/clip.mkv", 800, 700),
            done("/media/Shows/Night Train/Episode 03.mkv", 1000, 1000, status="skipped")]
    parts = learn.by_watch_folder(rows, ["/media/Shows", "/media/Shows/Night Train", "/media/Films/"])
    assert [(p["name"], p["watched"], p["files"], p["saved_bytes"]) for p in parts] == [
        ("/media/Films", True, 1, 2000), ("/media/Shows", True, 2, 1100), ("Unwatched", False, 1, 100)]


def test_a_watch_folder_with_nothing_converted_is_still_listed_and_unwatched_only_when_used():
    """What it tests: every watch folder has its part, also at zero; "Unwatched" appears only when something was converted outside."""
    parts = learn.by_watch_folder([done("/media/Shows/a.mkv", 100, 60)], ["/media/Shows", "/media/Films", "/media/Recordings"])
    assert [(p["name"], p["files"]) for p in parts] == [("/media/Films", 0), ("/media/Recordings", 0), ("/media/Shows", 1)]
    assert learn.by_watch_folder([], []) == []


def test_a_folder_whose_name_only_begins_the_same_is_another_folder():
    """What it tests: a file in "/media/Shows 2" is not counted under the watch folder "/media/Shows"."""
    parts = learn.by_watch_folder([done("/media/Shows 2/a.mkv", 100, 60)], ["/media/Shows"])
    assert [(p["name"], p["files"]) for p in parts] == [("/media/Shows", 0), ("Unwatched", 1)]


def test_with_no_watch_folder_everything_is_unwatched():
    """What it tests: a library converted by hand, with no watch folder, shows one part "Unwatched" with the whole saving."""
    parts = learn.by_watch_folder([done("/media/Films/a.mkv", 900, 300), done("/media/Films/b.mkv", 900, 500)], [])
    assert parts == [{"name": "Unwatched", "watched": False, "files": 2, "source_bytes": 1800, "saved_bytes": 1000}]
