"""The player has a volume control.

What is tested: beside the sound choice (Original, Optimized, Off) the player has a slider for how
loud the sound is, for "View video" and "View side by side" alike, since both are the one player.
The value is kept in the browser and used for every later video. "Off" stays the one way to mute:
the slider is disabled while the sound is off. A browser that does not let a page set the volume
(an iPhone or iPad, where the device's buttons do) shows a short note in place of the slider. The
page is read as text here; the slider was also moved in a real browser before the release (see
docs/testing.md). What each test checks is stated in its first line.
"""
import os

ROOT = os.path.dirname(os.path.dirname(__file__))
PAGE = open(os.path.join(ROOT, "web", "app.js"), encoding="utf-8").read()
CSS = open(os.path.join(ROOT, "web", "app.css"), encoding="utf-8").read()
PLAYER = PAGE[PAGE.index("function viewCompare("):PAGE.index("// ---------- about ----------")]


def test_the_slider_sets_the_videos_volume_and_remembers_it():
    """What it tests: moving the slider sets the sound's volume at once and stores the value in the browser."""
    assert 'E.volume = h("input", { type: "range", class: "cmpvolume", id: "cmp-volume", min: 0, max: 100, step: 1,' in PLAYER
    assert '"aria-label": "Volume"' in PLAYER
    assert "c.video.volume = c.volume;" in PLAYER and "localStorage.setItem(VOLUME_KEY, String(c.volume));" in PLAYER


def test_a_new_video_starts_at_the_remembered_volume():
    """What it tests: the player reads the stored value when it opens (full volume when there is none or it is not a number from 0 to 1) and applies it to every stream it starts."""
    assert 'const VOLUME_KEY = "vc-volume";' in PAGE
    assert "return said >= 0 && said <= 1 ? said : 1;" in PAGE
    assert "volume: savedVolume()," in PLAYER
    start = PAGE[PAGE.index("async function cmpPlay("):PAGE.index("function viewCompare(")] if "async function cmpPlay(" in PAGE else PAGE
    assert 'c.video.muted = c.sound === "off";\n    c.video.volume = c.volume;' in start


def test_off_stays_the_one_mute_and_disables_the_slider():
    """What it tests: the slider sits in the Sound group after "Off", there is no second mute button, and it is disabled while the sound is off."""
    assert 'pick("sound", "off", "Off", sound("off")), E.volume, E.volumeNote),' in PLAYER
    assert 'c.el.volume.disabled = c.sound === "off";' in PAGE
    assert "Mute" not in PLAYER


def test_where_a_page_cannot_set_the_volume_a_note_takes_the_sliders_place():
    """What it tests: the browser is asked whether it takes a volume; where it does not, the slider is hidden and a note points to the device's buttons."""
    assert "probe.volume = 0.5;\n  return probe.volume === 0.5;" in PAGE
    assert "if (!volumeCanBeSet()) { E.volume.hidden = true; E.volumeNote.hidden = false; }" in PLAYER
    assert '"Volume: use the device\'s buttons"' in PLAYER


def test_the_slider_has_a_style_of_its_own():
    """What it tests: a fixed width beside the buttons, the accent colour, and a faded look while disabled."""
    assert ".cmpvolume{width:110px;" in CSS and "accent-color:var(--accent)" in CSS and ".cmpvolume:disabled{opacity:.4" in CSS
