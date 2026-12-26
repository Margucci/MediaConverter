"""Folders the app creates look like the media folders they stand for.

What is tested: `folders.make` gives every level it creates the permissions and owner of the
matching level of the source's folder, leaves folders that already exist alone, and does not
fail when the storage refuses the change. A backup lands in folders made this way.
No ffmpeg is needed. What each test checks is stated in its first line.
"""
import os
import stat

from vc import folders


def mode(path):
    return stat.S_IMODE(os.stat(path).st_mode)


def test_new_levels_take_the_permissions_of_the_matching_source_levels(tmp_path):
    """What it tests: Shows (775) / Night Train (770) in the library give the same two modes in the output folder, not the default 755."""
    show = tmp_path / "media" / "Shows" / "Night Train"
    show.mkdir(parents=True)
    os.chmod(tmp_path / "media" / "Shows", 0o775), os.chmod(show, 0o770)
    out = tmp_path / "out"
    out.mkdir()
    os.chmod(out, 0o700)
    folders.make(str(out / "Shows" / "Night Train"), str(show))
    assert mode(out / "Shows") == 0o775 and mode(out / "Shows" / "Night Train") == 0o770
    assert mode(out) == 0o700, "a folder that was already there is not touched"
    assert os.stat(out / "Shows" / "Night Train").st_uid == os.stat(show).st_uid


def test_without_a_matching_source_level_the_parent_is_the_model(tmp_path):
    """What it tests: with no source folder given, a new folder takes the permissions of the folder it is created in."""
    out = tmp_path / "out"
    out.mkdir()
    os.chmod(out, 0o750)
    folders.make(str(out / "a" / "b"))
    assert mode(out / "a") == 0o750 and mode(out / "a" / "b") == 0o750


def test_a_refused_change_is_not_an_error(tmp_path, monkeypatch):
    """What it tests: storage with access lists may refuse chmod or chown: the folder is still created."""
    def refuse(*a, **k):
        raise PermissionError(1, "Operation not permitted")
    monkeypatch.setattr(folders.os, "chmod", refuse)
    monkeypatch.setattr(folders.os, "chown", refuse)
    folders.make(str(tmp_path / "out" / "Shows"), str(tmp_path))
    assert os.path.isdir(tmp_path / "out" / "Shows")


def test_an_existing_folder_is_left_alone(tmp_path):
    """What it tests: calling it for a folder that exists changes nothing and raises nothing."""
    os.chmod(tmp_path, 0o711)
    folders.make(str(tmp_path), str(tmp_path.parent))
    assert mode(tmp_path) == 0o711
