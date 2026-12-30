"""Settings file, window and key tree rules (FR-KEY-005, -030; FR-PREF-001, -002, -005, -007; NFR-SEC-007)."""
import json
import os
import stat
from dataclasses import replace

import pytest

from kelid.domain.settings import Settings
from kelid.services.private_dir import ensure_private_dir
from kelid.services.settings_store import LiveSettings, SettingsError, SettingsStore
from kelid.ui.keytree.tree import MemTree, TreeStyle
from kelid.ui.settings_dialog_presenter import KeyPageForm, SettingsDialogPresenter


def _folders(tree, fid=0):
    """{folder name: nested dict} and leaf names, as the tree would draw them."""
    out = {}
    for row in range(tree.nchild(fid)):
        ref, name, _ = tree.child(fid, row)
        out[name if ref >= 0 else tree.leaf_name(name)] = _folders(tree, ref) if ref >= 0 else None
    return out


def _tree(keys, **style):
    t = MemTree(TreeStyle(**style))
    t.add_keys(keys)
    return t


KEYS = [b"a:b:1", b"a:b:2", b"a:c"]


def test_folders_count_their_descendants():
    t = _tree(KEYS)
    assert _folders(t) == {b"a": {b"b": {b"1": None, b"2": None}, b"c": None}}
    assert (t.child(0, 0)[2], t.child(t.fid_of((b"a",)), 0)[2]) == (3, 2)


def test_flat_view_shows_every_whole_name():
    assert _folders(_tree(KEYS, flat=True)) == {k: None for k in KEYS}


def test_fold_level_keeps_the_rest_of_the_name_in_the_leaf():
    assert _folders(_tree([b"a:b:c:d"], max_level=2)) == {b"a": {b"b": {b"c:d": None}}}
    assert _folders(_tree([b"a:b:c:d"], max_level=2, last_part_only=False)) == {b"a": {b"b": {b"a:b:c:d": None}}}


@pytest.mark.parametrize("level", [0, 1])
def test_several_separators(level):
    t = _tree([b"a/b:c"], separators=(b":", b"/"), max_level=level)
    assert _folders(t) == ({b"a": {b"b": {b"c": None}}} if level == 0 else {b"a": {b"b:c": None}})


def test_a_separator_outside_ascii_and_one_that_is_a_regex_symbol():
    assert _folders(_tree(["a·b|c".encode()], separators=("·".encode(), b"|"))) == {b"a": {b"b": {b"c": None}}}


def test_regrouping_keeps_the_exact_key_bytes_types_and_ttls():
    keys = [b"x:\x00\xff", b"x:", b"plain"]
    t = MemTree()
    t.add_keys(keys, ["hash", "set", "string"], [5, -1, 7])
    u = t.rebuilt(False, set(), False, TreeStyle(separators=(b"-",)))
    assert u.all_keys() == keys
    assert [u.meta(i) for i in range(3)] == [("hash", 5), ("set", -1), ("string", 7)]


def test_find_uses_the_same_rules_as_add():
    t = _tree([b"a/b:c:d"], separators=(b":", b"/"), max_level=2)
    chain, idx = t.find(b"a/b:c:d")
    assert len(chain) == 2 and idx == 0


def test_settings_survive_a_restart(tmp_path):
    path = tmp_path / "settings.json"
    want = Settings(key_separator="/:", last_part_only=False, max_fold_level=3, scan_count=500, flat_view=True)
    LiveSettings(SettingsStore(path)).update(want)
    assert LiveSettings(SettingsStore(path)).current == want
    assert stat.S_IMODE(path.stat().st_mode) == 0o600


@pytest.mark.parametrize("text", ["{\"version\": 1, \"key_sep", "[]", "{}", "{\"version\": \"1\"}", ""])
def test_a_damaged_file_is_kept_and_defaults_are_used(tmp_path, text):
    path = tmp_path / "settings.json"
    path.write_text(text)
    live = LiveSettings(SettingsStore(path))
    assert live.current == Settings() and "damaged" in live.notice
    assert (tmp_path / "settings.json.bad").read_text() == text


def test_a_bad_value_falls_back_alone(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text(json.dumps({"version": 1, "key_separator": "", "scan_count": 10 ** 9, "max_fold_level": True,
                                "flat_view": True}))
    assert LiveSettings(SettingsStore(path)).current == Settings(flat_view=True)


def test_a_newer_file_is_never_overwritten(tmp_path):
    path = tmp_path / "settings.json"
    path.write_text('{"version": 2, "key_separator": "/"}')
    live = LiveSettings(SettingsStore(path))
    assert live.current == Settings() and "newer" in live.notice
    with pytest.raises(SettingsError):
        live.update(Settings(flat_view=True))
    assert live.current == Settings() and path.read_text() == '{"version": 2, "key_separator": "/"}'


@pytest.mark.skipif(os.name != "posix", reason="POSIX modes")
def test_folders_are_private_even_if_an_older_version_left_them_open(tmp_path):
    old = tmp_path / "old"
    old.mkdir()
    old.chmod(0o775)
    ensure_private_dir(old)
    ensure_private_dir(tmp_path / "new")
    assert [stat.S_IMODE(p.stat().st_mode) for p in (old, tmp_path / "new")] == [0o700, 0o700]


class View:
    def __init__(self):
        self.form, self.problem, self.closed = None, "", None

    def set_fold_choices(self, choices): self.choices = choices
    def set_key_page(self, form): self.form = form
    def get_key_page(self): return self.form
    def show_problem(self, text): self.problem = text
    def close_dialog(self, accepted): self.closed = accepted


def _dialog(live=None):
    view, live = View(), live or LiveSettings()
    p = SettingsDialogPresenter(view, live)
    p.on_opened()
    return p, view, live


@pytest.mark.parametrize("form", [KeyPageForm("", True, 0, "1000"), KeyPageForm(":", True, 0, "99"),
                                  KeyPageForm(":", True, 0, "10001"), KeyPageForm(":", True, 0, "²"),
                                  KeyPageForm(":::::;", True, 0, "1000")])
def test_the_window_refuses_values_out_of_range(form):
    p, view, live = _dialog()
    view.form = form
    p.on_save()
    assert view.problem and view.closed is None and live.current == Settings()


def test_save_tells_subscribers_and_keeps_the_flat_toggle():
    live = LiveSettings()
    live.update(Settings(flat_view=True))
    seen = []
    live.subscribe(seen.append)
    p, view, _ = _dialog(live)
    view.form = replace(view.form, separator="/", scan_count="200")
    p.on_save()
    assert view.closed is True
    assert seen == [Settings(key_separator="/", scan_count=200, flat_view=True)]


def test_reset_page_stores_nothing_until_save():
    live = LiveSettings()
    live.update(Settings(key_separator="/"))
    p, view, _ = _dialog(live)
    p.on_reset_page()
    assert view.form.separator == ":" and live.current.key_separator == "/"
    p.on_cancel()
    assert view.closed is False and live.current.key_separator == "/"


def test_changing_the_style_regroups_loaded_and_staged_keys_without_losing_any():
    from PySide6.QtWidgets import QApplication
    from kelid.ui.keytree.widget import KeyTreeWidget
    QApplication.instance() or QApplication([])
    w = KeyTreeWidget()
    w.add_keys([b"a:1", b"a:2"], ["string"] * 2, [-1] * 2)
    w.begin_staging()
    w.stage_keys([b"a:1", b"a:2", b"a:3"], ["string"] * 3, [-1] * 3)
    w.set_style(TreeStyle(flat=True), True)
    assert w.model().rowCount() == 2 and w.select_key(b"a:2") == ("string", -1)
    w.commit_staging("alpha", [])                       # the refresh that was running uses the new rules too
    assert w.model().rowCount() == 3
    w.set_style(TreeStyle(), True)
    assert w.model().rowCount() == 1 and w.select_key(b"a:3") == ("string", -1)
    w.close()
