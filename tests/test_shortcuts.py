import re
from pathlib import Path

from kelid.ui.guide_content import TOPICS
from kelid.ui.shortcuts_content import GROUPS
from kelid.ui.shortcuts_dialog_presenter import ShortcutsDialogPresenter

UI = Path(__file__).parent.parent / "src" / "kelid" / "ui"
LITERAL = re.compile(r'''f?"((?:Ctrl|Alt|Shift|Meta)\+(?:\{[^}"]*\}|[^"\s(){}])+|F\d{1,2}|Esc|Escape|Delete)"''')
STANDARD = {"New": "Ctrl+N", "Delete": "Delete", "Quit": "Ctrl+Q", "HelpContents": "F1"}
ALIAS = {"Escape": "Esc", "Ctrl+/": "Ctrl+?", "Ctrl+Shift+/": "Ctrl+?", "Ctrl+Shift+?": "Ctrl+?"}                   # the same key, written another way
LISTED = {key for _area, rows in GROUPS for keys, _text in rows for key in keys.split(", ")}


def _bound() -> set[str]:
    found = set()
    for path in UI.rglob("*.py"):
        if path.name.startswith("shortcuts_") or path.name == "guide_content.py":
            continue
        source = path.read_text()
        found |= {re.sub(r"\{.*\}", "1", key) for key in LITERAL.findall(source)}          # f"Ctrl+{i + 1}"
        found |= {STANDARD[name] for name in re.findall(r"StandardKey\.(\w+)", source)}
    return {ALIAS.get(key, key) for key in found}


def test_every_shortcut_in_the_code_is_in_the_list():
    bound = _bound()
    assert {"Ctrl+N", "Alt+1", "Ctrl+,", "Shift+F5", "Ctrl+M"} <= bound      # the scan still finds them
    assert not bound - LISTED, f"add to shortcuts_content.py: {sorted(bound - LISTED)}"


def test_the_window_and_the_guide_show_the_same_list():
    class View:
        def set_groups(self, groups): self.groups = groups
        def close_dialog(self): self.closed = True

    view = View()
    ShortcutsDialogPresenter(view).on_close()
    page = dict(TOPICS)["Keyboard shortcuts"]
    assert view.closed and [area for area, _ in view.groups] == [area for area, _ in GROUPS]
    assert all(text.replace("'", "&#x27;") in page for _a, rows in GROUPS for _k, text in rows)
