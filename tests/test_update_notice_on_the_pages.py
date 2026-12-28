"""The update notice and "Prepare for update" as the pages show them (the server side is in
test_update_notice.py and test_prepare_for_update.py).

What is tested: the button carries the explanation that was agreed word for word; the notice with the button is
for Admins while the state of a preparation is shown to everyone; Start is not offered while an update is being
prepared; the header says what state the app is in; Settings > System has the switch of the check, "Check now",
the same button and the install steps; the install steps name the image; the README says what the check sends.
"""
import os

from vc import config, update

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
read = lambda *parts: open(os.path.join(ROOT, *parts), encoding="utf-8").read()  # noqa: E731
PAGE = read("web", "app.js")
AGREED = ("Finishes the files being worked on now and starts no new ones. When it's safe to update, you'll see a message here "
          "with the install steps. Nothing is installed automatically, and you can cancel at any time.")


def test_the_button_explains_itself_in_the_agreed_words():
    assert f'const PREPARE_TEXT = "{AGREED}";' in PAGE
    assert PAGE.count("PREPARE_TEXT") >= 3, "the Queue page and Settings show the same text"


def test_the_notice_is_for_admins_and_the_state_is_for_everyone():
    notices = PAGE[PAGE.index("function updateNotices(st) {"):PAGE.index("function viewQueue() {")]
    assert "if (n && can(\"admin\")) {" in notices
    assert notices.index("if (p) {") < notices.index('if (n && can("admin")) {'), "a preparation is shown whoever is signed in"
    assert 'h("button", { need: "admin", type: "button", id: "prepare-cancel"' in notices
    assert '`Version ${n.latest} is available. `' in notices and '"Nothing is installed automatically. `' not in notices
    # Since 0.15.1 both folds are built by keptFold, which keeps them open across the page's redraws.
    assert 'keptFold("notice-changes", "What changed", whatChanged(n))' in notices and 'keptFold("notice-steps", "Install steps", installSteps(u.image))' in notices
    assert "It is safe to update now. " in notices and "still in work. " in notices


def test_the_header_and_the_rundown_follow_a_preparation():
    header = PAGE[PAGE.index("function renderHeader() {"):PAGE.index("// ---------- queue view ----------")]
    assert 'preparing ? (preparing.ready ? "Safe to update" : `Preparing for update · ${work || "finishing"}`)' in header
    assert "const start = settings.paused && !preparing && !started" in PAGE


def test_settings_has_the_switch_check_now_and_the_steps():
    assert config.DEFAULTS["update_check"] is True
    assert '["update_check", "Tell me when a newer version is available", "checkbox"' in PAGE
    assert '{ id: "system", title: "System", groups: [["Updates", ["update_check"]], ["Development", ["dev_mode"]]] }' in PAGE
    panel = PAGE[PAGE.index("function updatePanel(st, switchGroup) {"):PAGE.index("function viewSettings() {")]
    assert 'await api("/update/check", "POST");' in panel and '"Check now")' in panel
    assert '"Prepare for update")' in panel and '"Cancel preparation")' in panel and "installSteps(u.image)" in panel
    steps = PAGE[PAGE.index("function installSteps(image) {"):PAGE.index("// What changed in the versions")]
    assert "docker compose pull" in steps and "docker compose up -d" in steps and update.IMAGE in steps


def test_the_readme_says_what_the_check_sends():
    readme = read("README.md")
    assert "raw.githubusercontent.com" in readme and "It installs nothing" in readme
    assert "Nothing about your installation is sent" in readme and "Tell me when a newer version is available" in readme
