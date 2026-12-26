from kelid.domain.profile import ConnectionProfile
from kelid.domain.url import UrlError, parse_redis_url
from kelid.services.connection_tester import TestResult, classify_error
from kelid.services.profile_store import ProfileStore
from kelid.ui.main_window_presenter import MainWindowPresenter
from kelid.ui.server_dialog_presenter import ServerDialogPresenter, ServerForm


class FakeSecrets:
    def __init__(self): self.d = {}
    def get(self, k): return self.d.get(k)
    def set(self, k, v): self.d[k] = v
    def delete(self, k): self.d.pop(k, None)


class FakeDialogView:
    def __init__(self, form=None):
        self.form = form or ServerForm(name="x")
        self.status = []; self.errors = {}; self.closed = None; self.busy = []; self.url_error = ""
        self.tls_enabled = None; self.warn = None
    def set_title(self, t): self.title = t
    def set_form(self, f): self.form = f
    def get_form(self): return self.form
    def set_password_placeholder(self, t): self.ph = t
    def show_field_errors(self, e): self.errors = e
    def show_url_error(self, m): self.url_error = m
    def set_url(self, text): self.url = text
    def set_tls_fields_enabled(self, e): self.tls_enabled = e
    def set_skip_verify_warning_visible(self, v): self.warn = v
    def set_ssh_fields_enabled(self, e): self.ssh_enabled = e
    def set_ssh_auth_fields(self, a): self.ssh_auth = a
    def set_ssh_secret_placeholder(self, t): self.ssh_ph = t
    def set_ssh_more(self, hops): self.form = __import__('dataclasses').replace(self.form, ssh_more=list(hops)); self.more_shown = list(hops)
    def set_ssh_more_auth_fields(self, i, a): self.more_auth = (i, a)
    def set_ssh_add_enabled(self, e): self.add_enabled = e
    def show_status(self, t, k): self.status.append((t, k))
    def set_busy(self, b): self.busy.append(b)
    def close_dialog(self, a): self.closed = a


def sync_run(fn, done): done(fn())


def make(tmp_path, view=None, profile=None, tester=None):
    store = ProfileStore(tmp_path / "p.json"); sec = FakeSecrets(); saved = []
    view = view or FakeDialogView()
    p = ServerDialogPresenter(view, store, sec, sync_run, profile, saved.append,
                              tester or (lambda pr, pw, ssh=None: TestResult(True, "ok")))
    return p, view, store, sec, saved


def test_url_parse():
    r = parse_redis_url("rediss://user:p%40ss@host:6380/2")
    assert (r.host, r.port, r.db, r.username, r.password, r.tls) == ("host", 6380, 2, "user", "p@ss", True)
    for bad in ("http://x", "redis://", "redis://h/abc"):
        try: parse_redis_url(bad); assert False
        except UrlError: pass


def test_url_parse_accepts_jdbc_prefix_and_quotes():
    r = parse_redis_url("jdbc:redis://192.0.2.10:6379/0")
    assert (r.host, r.port, r.db, r.tls) == ("192.0.2.10", 6379, 0, False)
    r = parse_redis_url('  "JDBC:rediss://u:p@h:6380/3"  ')
    assert (r.host, r.port, r.db, r.username, r.tls) == ("h", 6380, 3, "u", True)


def test_paste_url_fills_form(tmp_path):
    p, v, *_ = make(tmp_path)
    p.on_url_pasted("rediss://user:p%40ss@host:6380/2")
    f = v.form
    assert (f.host, f.port, f.db, f.username, f.password, f.tls) == ("host", "6380", "2", "user", "p@ss", True)
    assert v.tls_enabled is True


def test_paste_url_stays_visible_with_the_password_masked(tmp_path):
    p, v, *_ = make(tmp_path)
    p.on_url_pasted("jdbc:redis://192.0.2.10:6379/0")
    assert v.url == "redis://192.0.2.10:6379/0"
    p.on_url_pasted("rediss://user:p%40ss@host:6380/2")
    assert v.url == "rediss://user:*****@host:6380/2" and "p@ss" not in v.url
    p.on_url_pasted(v.url)                      # re-reading the masked text keeps the real password
    assert v.form.password == "p@ss" and v.form.host == "host"


def test_save_validates_and_persists(tmp_path):
    p, v, store, sec, saved = make(tmp_path)
    v.form = ServerForm(name="", port="abc")
    p.on_save_clicked()
    assert {"name", "port"} <= set(v.errors) and v.closed is None and not store.load()
    v.form = ServerForm(name="Prod", host="h", port="6380", env="prod", password="s3cret")
    p.on_save_clicked()
    assert v.closed is True and saved[0].has_password
    loaded = store.load()[0]
    assert loaded.name == "Prod" and loaded.port == 6380 and loaded.env == "prod"
    assert "s3cret" not in (tmp_path / "p.json").read_text()
    assert sec.d[loaded.id] == "s3cret"


def test_edit_keeps_password_when_empty(tmp_path):
    prof = ConnectionProfile(name="a", has_password=True)
    p, v, store, sec, _ = make(tmp_path, profile=prof)
    sec.d[prof.id] = "old"
    p.on_opened()
    assert v.form.password == "" and v.ph
    v.form.name = "b"
    p.on_save_clicked()
    assert store.load()[0].name == "b" and store.load()[0].has_password and sec.d[prof.id] == "old"


def test_test_connection_uses_form_and_stored_password(tmp_path):
    seen = []
    prof = ConnectionProfile(name="a", has_password=True)
    p, v, store, sec, _ = make(tmp_path, profile=prof, tester=lambda pr, pw, ssh=None: (seen.append(pw), TestResult(False, "bad", "WRONGPASS"))[1])
    sec.d[prof.id] = "old"; p.on_opened(); v.form.name = "a"
    p.on_test_clicked()
    assert seen == ["old"] and v.busy == [True, False] and v.status[-1][1] == "error"
    assert "WRONGPASS" in v.status[-1][0] and not store.load()  # nothing persisted


def test_tls_toggle_and_skip_warning(tmp_path):
    p, v, *_ = make(tmp_path)
    p.on_opened(); assert v.tls_enabled is False
    p.on_tls_toggled(True); assert v.tls_enabled is True
    p.on_skip_verify_toggled(True); assert v.warn is True


def test_classify():
    import socket
    assert classify_error(socket.gaierror(-2, "Name or service not known"))[0] == "DNS failure"
    assert classify_error(ConnectionRefusedError("Error 111 connecting"))[0] == "connection refused"
    assert classify_error(Exception("WRONGPASS invalid username-password pair"))[0] == "authentication failed"


class FakeMain:
    def __init__(self):
        self.rows = []; self.enabled = None; self.can_close = None; self.hint = None; self.ok = True
        self.msgs = []; self.sel = None; self.panel = "unset"; self.removed = []; self.dbs = {}; self.states = {}
    def set_title(self, t): pass
    def show_servers(self, r): self.rows = r
    def select_server(self, i): self.sel = i
    def set_server_actions_enabled(self, e, c): self.enabled = e; self.can_close = c
    def set_log_action_enabled(self, e): self.can_log = e
    def show_empty_hint(self, v): self.hint = v
    def show_panel(self, pid): self.panel = pid
    def remove_panel(self, pid): self.removed.append(pid)
    def set_server_state(self, pid, st, tx): self.states[pid] = (st, tx)
    def show_databases(self, pid, dbs, cur, more=0, hidden=0, hidden_keys=0): self.dbs[pid] = (dbs, cur); self.hidden = (hidden, hidden_keys)
    def clear_databases(self, pid): self.dbs.pop(pid, None)
    def confirm(self, t, x): return self.ok
    def show_message(self, m): self.msgs.append(m)


class FakeBrowserPresenter:
    def __init__(self): self.closed = False; self.dbs = []
    def on_db_changed(self, db): self.dbs.append(db)
    def on_closed(self): self.closed = True


def test_main_presenter_add_edit_delete(tmp_path):
    store = ProfileStore(tmp_path / "p.json"); sec = FakeSecrets(); v = FakeMain()
    opened = []; browsed = []

    def open_browser(prof, events):
        bp = FakeBrowserPresenter(); browsed.append((prof, events, bp)); return bp
    mp = MainWindowPresenter(v, store, sec, lambda prof, cb: opened.append((prof, cb)), open_browser)
    mp.on_opened(); assert v.hint is True and v.enabled is False
    mp.on_add_server(); prof, cb = opened[-1]; assert prof is None
    new = ConnectionProfile(name="A", env="prod"); store.upsert(new); cb(new)
    assert len(v.rows) == 1 and v.rows[0].color == "#B42318" and v.hint is False and v.enabled and v.sel == new.id
    mp.on_edit_server(); assert opened[-1][0].id == new.id
    mp.on_open_server(); assert browsed[-1][0].id == new.id and v.panel == new.id and v.can_close
    mp.on_open_server(); assert len(browsed) == 1            # already open: just shows its panel
    mp.on_state(new.id, "connected", "Connected"); assert v.states[new.id] == ("connected", "Connected")
    mp.on_databases(new.id, [(0, 5), (2, 1)], 0); assert v.dbs[new.id] == ([(0, 5), (2, 1)], 0)
    mp.on_database_selected(new.id, 2); assert browsed[-1][2].dbs == [2] and v.panel == new.id
    mp.on_edit_server(); assert v.msgs                        # open server: told changes apply on reopen
    mp.on_close_server()
    assert browsed[-1][2].closed and v.removed == [new.id] and v.panel is None and v.can_close is False and new.id not in v.dbs
    v.ok = False; mp.on_delete_server(); assert len(v.rows) == 1
    mp.on_open_server()
    v.ok = True; mp.on_delete_server(); assert v.rows == [] and v.hint is True and store.load() == []
    assert browsed[-1][2].closed and v.removed[-1] == new.id


def test_guide_presenter_lists_and_shows_topics():
    from kelid.ui.guide_presenter import GuidePresenter

    class V:
        def __init__(self): self.t = None; self.sel = None; self.shown = []
        def set_topics(self, t): self.t = t
        def select_topic(self, i): self.sel = i
        def show_topic(self, title, html): self.shown.append(title)
    v = V(); g = GuidePresenter(v, [("A", "<p>a</p>"), ("B", "<p>b</p>")])
    g.on_opened(); assert v.t == ["A", "B"] and v.sel == 0 and v.shown == ["A"]
    g.on_topic_selected(1); g.on_topic_selected(5); assert v.shown == ["A", "B"]


def test_main_presenter_opens_guide(tmp_path):
    called = []
    mp = MainWindowPresenter(FakeMain(), ProfileStore(tmp_path / "p.json"), FakeSecrets(), None, None, lambda: called.append(1))
    mp.on_show_guide(); assert called == [1]


# ---- hiding databases in the sidebar ------------------------------------------------------------
def _open_main(tmp_path, hidden=()):
    store = ProfileStore(tmp_path / "p.json")
    prof = ConnectionProfile(name="s", hidden_dbs=list(hidden))
    store.upsert(prof)
    opened = []
    mp = MainWindowPresenter(FakeMain(), store, FakeSecrets(), None, None,
                             open_databases=lambda *a: opened.append(a))
    mp.on_opened(); mp._selected = prof.id; mp._open[prof.id] = object()
    return mp, mp._view, store, prof, opened


ROWS = [(0, 5), (1, 0), (2, 0), (3, 9), (4, 0)]


def test_profile_hidden_dbs_default_and_cleanup():
    assert ConnectionProfile(name="a").hidden_dbs == []
    assert ConnectionProfile(name="a", hidden_dbs=[3, 1, 3, -2, True, "x"]).hidden_dbs == [1, 3]
    assert ConnectionProfile.from_dict({"name": "old"}).hidden_dbs == []


def test_hidden_databases_are_filtered_and_counted(tmp_path):
    mp, v, store, prof, _ = _open_main(tmp_path, hidden=[1, 2, 3])
    mp.on_databases(prof.id, ROWS, 0)
    assert v.dbs[prof.id] == ([(0, 5), (4, 0)], 0) and v.hidden == (3, 1)        # 3 hidden, 1 of them has keys


def test_the_database_in_use_is_never_hidden(tmp_path):
    mp, v, store, prof, _ = _open_main(tmp_path, hidden=[0, 1])
    mp.on_databases(prof.id, ROWS, 0)
    assert [d for d, _ in v.dbs[prof.id][0]] == [0, 2, 3, 4] and v.hidden == (1, 0)


def test_cluster_single_database_ignores_the_hidden_list(tmp_path):
    mp, v, store, prof, _ = _open_main(tmp_path, hidden=[0])
    mp.on_databases(prof.id, [(0, 2)], 0)
    assert v.dbs[prof.id] == ([(0, 2)], 0) and v.hidden == (0, 0)


def test_choosing_databases_saves_and_applies_live(tmp_path):
    mp, v, store, prof, opened = _open_main(tmp_path)
    mp.on_databases(prof.id, ROWS, 0)
    mp.on_choose_databases()
    name, rows, current, hidden, apply = opened[0]
    assert (name, rows, current, hidden) == ("s", ROWS, 0, [])
    apply([1, 2, 4])
    assert [d for d, _ in v.dbs[prof.id][0]] == [0, 3] and v.hidden == (3, 0)
    assert store.load()[0].hidden_dbs == [1, 2, 4]                                # saved to disk
    mp.on_show_all_databases()
    assert len(v.dbs[prof.id][0]) == 5 and store.load()[0].hidden_dbs == []


def test_databases_dialog_presenter_apply_keeps_unlisted_hidden_numbers():
    from kelid.ui.databases_dialog_presenter import DatabasesDialogPresenter

    class V:
        def __init__(self): self.rows = None; self.checked = []; self.closed = None
        def set_title(self, t): self.title = t
        def set_rows(self, r): self.rows = r
        def get_checked(self): return list(self.checked)
        def set_all_checked(self, dbs): self.checked = list(dbs)
        def close_dialog(self, ok): self.closed = ok
    v, out = V(), []
    p = DatabasesDialogPresenter(v, "s", ROWS, 3, [1, 999], out.append)
    p.on_opened()
    assert v.title == "Databases on s"
    assert [(r.db, r.checked, r.enabled) for r in v.rows] == [(0, True, True), (1, False, True), (2, True, True),
                                                               (3, True, False), (4, True, True)]
    assert v.rows[3].label.endswith("(in use)") and v.rows[1].label == "DB 1   ·   empty"
    p.on_select_non_empty(); assert v.checked == [0, 3]
    p.on_apply()
    assert out == [[1, 2, 4, 999]] and v.closed is True                            # 999 was not listed: kept
    p.on_select_none(); assert v.checked == [3]
    p.on_select_all(); assert v.checked == [0, 1, 2, 3, 4]
