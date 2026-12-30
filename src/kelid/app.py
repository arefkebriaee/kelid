"""Composition root."""
from __future__ import annotations

import os
import sys

from pathlib import Path

from PySide6.QtCore import QTimer, QUrl
from PySide6.QtGui import QDesktopServices, QGuiApplication, QIcon
from PySide6.QtWidgets import QApplication

import kelid
from kelid.domain.profile import ConnectionProfile
from kelid.domain.ssh import secret_key
from kelid.services.audit_log import FileAuditSink
from kelid.services.connection_tester import test_connection
from kelid.services.host_key_policy import HostKeyPolicy
from kelid.services.known_hosts import KnownHosts
from kelid.services.profile_store import ProfileStore
from kelid.services.secret_store import KeyringSecretStore
from kelid.services.private_dir import ensure_private_dir
from kelid.services.session import Session
from kelid.services.settings_store import LiveSettings, SettingsStore
from kelid.ui.settings_dialog_presenter import SettingsDialogPresenter
from kelid.ui.settings_dialog_view import SettingsDialogView
from kelid.ui.shortcuts_dialog_presenter import ShortcutsDialogPresenter
from kelid.ui.shortcuts_dialog_view import ShortcutsDialogView
from kelid.services.update_download import HttpsDownloader
from kelid.services.update_fetcher import HttpsFetcher
from kelid.services.update_health import UpdateHealth
from kelid.services.update_install import UpdateInstaller, detect_appimage, detect_deb_install, start_detached
from kelid.services.update_service import UpdateService
from kelid.services.update_store import UpdateStore
from kelid.services.update_verify import PINNED_KEYS, PinnedKeyVerifier
from kelid.ui.browser_presenter import BrowserPresenter
from kelid.ui.browser_view import BrowserView
from kelid.ui.command_log_presenter import CommandLogPresenter
from kelid.ui.confirm_dialog_presenter import ConfirmDialogPresenter, ConfirmSpec
from kelid.ui.host_key_asker import HostKeyAsker
from kelid.ui.preview_policy import PreviewPolicy
from kelid.ui.conflict_dialog_presenter import ConflictDialogPresenter, ConflictSpec
from kelid.ui.conflict_dialog_view import ConflictDialogView
from kelid.ui.edit_dialog_presenter import EditDialogPresenter
from kelid.ui.edit_dialog_view import EditDialogView
from kelid.ui.field_delete_flow import FieldDeleteFlow
from kelid.ui.add_entry_dialog_presenter import AddEntryDialogPresenter
from kelid.ui.add_entry_dialog_view import AddEntryDialogView
from kelid.ui.publish_dialog_presenter import PublishDialogPresenter
from kelid.ui.publish_dialog_view import PublishDialogView
from kelid.ui.stream_write_flow import StreamWriteFlow
from kelid.ui.bulk_delete_dialog_presenter import BulkDeletePresenter
from kelid.ui.bulk_delete_dialog_view import BulkDeleteDialogView
from kelid.services.console_session import ConsoleSession
from kelid.domain.pubsub import Inbox
from kelid.services.pubsub_session import PubSubSession
from kelid.services.history_store import HistoryStore
from kelid.ui.console_presenter import ConsolePresenter
from kelid.ui.console_view import ConsoleView
from kelid.ui.pubsub_presenter import PubSubPresenter
from kelid.ui.pubsub_view import PubSubView
from kelid.ui.key_ops_flow import KeyOpsFlow
from kelid.ui.prompt_dialog_presenter import PromptDialogPresenter, PromptSpec
from kelid.ui.prompt_dialog_view import PromptDialogView
from kelid.ui.confirm_dialog_view import ConfirmDialogView
from kelid.ui.guide_presenter import GuidePresenter
from kelid.ui.guide_view import GuideView
from kelid.ui.main_window_presenter import MainWindowPresenter
from kelid.ui.main_window_view import MainWindowView
from kelid.ui.qt_async import QtAsync, QtScheduler, QtWatch
from kelid.ui.server_dialog_presenter import ServerDialogPresenter
from kelid.ui.databases_dialog_presenter import DatabasesDialogPresenter
from kelid.ui.databases_dialog_view import DatabasesDialogView
from kelid.ui.server_dialog_view import ServerDialogView
from kelid.ui.theme import QSS
from kelid.ui.update_banner_presenter import UpdateBannerPresenter
from kelid.ui.update_banner_view import UpdateBannerView
from kelid.ui.update_dialog_presenter import UpdateDialogPresenter
from kelid.ui.update_dialog_view import UpdateDialogView
from kelid.ui.value_panel_presenter import ValuePanelPresenter


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Kelid")
    QGuiApplication.setDesktopFileName("kelid")     # matches kelid.desktop, so the shell shows the right icon
    app.setWindowIcon(QIcon((Path(__file__).parent / "ui" / "assets" / "kelid.svg").as_posix()))
    app.setStyleSheet(QSS)
    store, secrets, run_async, watch = ProfileStore(), KeyringSecretStore(), QtAsync(), QtWatch()
    scheduler = QtScheduler()
    for folder in (store.path.parent, store.path.parent / "history"):
        ensure_private_dir(folder)
    settings = LiveSettings(SettingsStore(store.path.parent / "settings.json"))
    audit = FileAuditSink(store.path.parent / "audit.log") if hasattr(store, "path") else None
    window = MainWindowView()
    known_hosts = KnownHosts(store.path.parent / "known_hosts")

    def host_key_policy(name: str, env: str) -> HostKeyPolicy:
        """Unknown SSH host keys are put to the user in the confirm dialog; changed keys are refused (FR-CONN-011)."""
        return HostKeyPolicy(known_hosts, HostKeyAsker(lambda fn: scheduler.post_delayed(0, fn), ask_confirm, name, env))

    def ssh_secrets(profile: ConnectionProfile):
        """hop index -> its saved password or key passphrase. Read on the session thread: the keychain may block."""
        def get(i: int) -> str | None:
            if i >= len(profile.ssh) or not profile.ssh[i].has_secret:
                return None
            return secrets.get(secret_key(profile.id, i))
        return get

    def open_dialog(profile: ConnectionProfile | None, on_saved) -> None:
        view = ServerDialogView(window)
        def tester(p, pw, ssh_secrets=None):
            return test_connection(p, pw, host_key_verifier=host_key_policy(p.name or "new server", p.env),
                                   ssh_password_provider=lambda i: (ssh_secrets or [])[i] if i < len(ssh_secrets or []) else None)
        presenter = ServerDialogPresenter(view, store, secrets, run_async, profile, on_saved, tester=tester,
                                       forget_host_keys=known_hosts.forget)
        view.set_presenter(presenter)
        presenter.on_opened()
        view.exec()

    def open_databases(name, databases, current, hidden, on_apply) -> None:
        view = DatabasesDialogView(window)
        presenter = DatabasesDialogPresenter(view, name, databases, current, hidden, on_apply)
        view.set_presenter(presenter)
        presenter.on_opened()
        view.exec()

    def ask_confirm(spec: ConfirmSpec, on_accepted, parent=None) -> None:
        view = ConfirmDialogView(parent or window)
        presenter = ConfirmDialogPresenter(view, spec, on_accepted)
        view.set_presenter(presenter)
        presenter.on_opened()
        view.exec()

    def ask_conflict(spec: ConflictSpec, on_choice) -> None:
        view = ConflictDialogView(window)
        chosen: list[str] = []
        presenter = ConflictDialogPresenter(view, spec, lambda c: chosen.append(c))
        view.set_presenter(presenter)
        presenter.on_opened()
        view.exec()
        on_choice(chosen[0] if chosen else "cancel")        # Esc / close is a cancel

    def ask_prompt(spec: PromptSpec, on_answer) -> None:
        view = PromptDialogView(window)
        answers: list[str] = []
        presenter = PromptDialogPresenter(view, spec, answers.append)
        view.set_presenter(presenter)
        presenter.on_opened()
        view.exec()
        on_answer(answers[0] if answers else None)           # Esc / close is a cancel

    def open_browser(profile: ConnectionProfile, events) -> BrowserPresenter:
        # the password is read inside the session thread: the keychain may block
        pw = (lambda: secrets.get(profile.id)) if profile.has_password else (lambda: None)
        session = Session(profile, pw, scheduler=scheduler, audit=audit,
                          host_key_verifier=host_key_policy(profile.name, profile.env) if profile.ssh else None,
                          ssh_password_provider=ssh_secrets(profile))
        view = BrowserView()
        vp = ValuePanelPresenter(view.value_panel, session, watch)
        view.value_panel.set_presenter(vp)
        lp = CommandLogPresenter(view.log_view, session.log, scheduler, profile.name)
        view.log_view.set_presenter(lp)
        preview = PreviewPolicy(profile, ask_confirm, store.upsert)

        def edit(request, on_done) -> None:
            if request.kind in ("hash_delete", "set_delete", "zset_delete", "list_delete"):
                FieldDeleteFlow(session, watch, profile, preview, view.show_notice, on_done).start(request)
                return
            if request.kind in ("stream_delete", "stream_ack"):
                StreamWriteFlow(session, watch, profile, preview, view.show_notice, on_done).start(request)
                return
            if request.kind == "stream_add":
                av = AddEntryDialogView(window)
                av.set_value_font(settings.current.value_font, settings.current.value_font_size)
                ap = AddEntryDialogPresenter(av, session, watch, profile, preview, request.key, request.loaded,
                                             view.show_notice, on_done)
                av.set_presenter(ap)
                ap.on_opened()
                av.exec()
                return
            ev = EditDialogView(window)
            ev.set_value_font(settings.current.value_font, settings.current.value_font_size)
            ep = EditDialogPresenter(ev, session, watch, profile, preview, ask_conflict, request, on_done)
            ev.set_presenter(ep)
            ep.on_opened()
            ev.exec()

        def key_op(op, key, typ, on_done, ttl=-1) -> None:
            flow = KeyOpsFlow(session, watch, profile, preview, ask_prompt, view.show_notice, on_done)
            if op == "duplicate":
                flow.duplicate(key, typ, ttl)
            else:
                {"rename": flow.rename, "ttl": flow.ttl, "delete": flow.delete}[op](key, typ)

        def bulk(pattern, types, on_done) -> None:
            def start(text) -> None:
                if text is None:
                    return
                dv = BulkDeleteDialogView(window)
                dp = BulkDeletePresenter(dv, session, watch, profile, text, types, on_done)
                dv.set_presenter(dp)
                dp.on_opened()
                dv.exec()
            spec = PromptSpec("Delete keys by pattern", "Which keys? Use a glob pattern: * any characters, ? one character, "
                              "[ab] a set. Nothing is deleted until you have seen the list and confirmed.", "Key pattern",
                              pattern or "", lambda t: "" if t.strip() else "Enter a pattern (* matches every key).", "Find keys")
            ask_prompt(spec, start)

        consoles: dict = {}

        def open_console() -> None:
            if "view" in consoles:
                consoles["view"].show()
                consoles["view"].raise_()
                consoles["view"].activateWindow()
                return
            cs = ConsoleSession(profile, pw, session.log, audit=audit, endpoint_provider=session.tunnel_endpoint)
            hist = HistoryStore(store.path.parent / "history" / f"{profile.id}.jsonl" if hasattr(store, "path") else None,
                                limit=lambda: settings.current.history_size)
            cv = ConsoleView()
            cp = ConsolePresenter(cv, cs, watch, profile, hist, ask_confirm, on_close=lambda: consoles.pop("view", None))
            cv.set_presenter(cp)
            consoles["view"] = cv
            cp.on_opened()
            cv.show()

        pubsubs: dict = {}

        def open_pubsub() -> None:
            if "view" in pubsubs:
                pubsubs["view"].show()
                pubsubs["view"].raise_()
                pubsubs["view"].activateWindow()
                return
            ps = PubSubSession(profile, pw, session.log, Inbox(),
                               protocol_provider=lambda: session.info.protocol if session.info else None,
                               endpoint_provider=session.tunnel_endpoint)
            pv = PubSubView()

            def publish(channel: bytes) -> None:
                dv = PublishDialogView(pv)
                dv.set_value_font(settings.current.value_font, settings.current.value_font_size)
                asking = PreviewPolicy(profile, lambda s, a: ask_confirm(s, a, dv), store.upsert)
                dp = PublishDialogPresenter(dv, session, watch, profile, asking, channel, view.show_notice)
                dv.set_presenter(dp)
                dp.on_opened()
                dv.exec()
            pp = PubSubPresenter(pv, ps, profile, on_close=lambda: pubsubs.pop("view", None), publish=publish)
            pv.set_presenter(pp)
            pubsubs["view"] = pv
            pp.on_opened()
            pv.show()

        def close_pubsub() -> None:
            pv = pubsubs.pop("view", None)
            if pv is not None:
                pv.close()

        def close_console() -> None:
            cv = consoles.pop("view", None)
            if cv is not None:
                cv.close()

        bp = BrowserPresenter(view, session, watch, profile, events, vp, lp, scheduler,
                              editor=edit, key_ops=key_op, bulk=bulk, console=open_console, console_close=close_console,
                              pubsub=open_pubsub, pubsub_close=close_pubsub, settings=settings)
        view.set_presenter(bp)
        window.add_panel(profile.id, view)
        bp.on_opened()
        return bp

    def open_settings() -> None:
        view = SettingsDialogView(window)
        presenter = SettingsDialogPresenter(view, settings)
        view.set_presenter(presenter)
        presenter.on_opened()
        view.exec()

    def open_shortcuts() -> None:
        active = QApplication.activeWindow() or window       # over whichever window asked for it
        if isinstance(active, ShortcutsDialogView):
            return
        view = ShortcutsDialogView(active)
        presenter = ShortcutsDialogPresenter(view)
        view.set_presenter(presenter)
        view.exec()
        view.deleteLater()

    def open_guide() -> None:
        view = GuideView(window)
        gp = GuidePresenter(view)
        view.set_presenter(gp)
        gp.on_opened()
        view.exec()

    verifier = PinnedKeyVerifier(PINNED_KEYS)
    updates = UpdateService(HttpsFetcher(), verifier, UpdateStore(store.path.parent / "update.json"), kelid.__version__,
                            configured=verifier.configured)
    health = UpdateHealth(store.path.parent / "update_pending.json")
    health_state = health.on_start(kelid.__version__)           # a freshly installed version is on probation until it stays up
    restored = health.rollback() if health_state == "rollback" else None
    installer = UpdateInstaller(detect_appimage(os.environ), HttpsDownloader(), health=health)

    def restart(path) -> None:
        start_detached(path)
        app.quit()

    banner = UpdateBannerView()
    bp_update = UpdateBannerPresenter(banner, updates, run_async, lambda url: QDesktopServices.openUrl(QUrl(url)),
                                      installer=installer, post_ui=lambda fn: scheduler.post_delayed(0, fn), restart=restart,
                                      deb_install=detect_deb_install(sys.executable))
    banner.set_presenter(bp_update)
    window.add_banner(banner)
    bp_update.on_opened()

    def open_updates() -> None:
        view = UpdateDialogView(window)
        dp = UpdateDialogPresenter(view, updates, run_async, bp_update.show_available)
        view.set_presenter(dp)
        dp.on_opened()
        view.exec()

    presenter = MainWindowPresenter(window, store, secrets, open_dialog, open_browser, open_guide, open_updates, kelid.__version__, open_databases, open_settings, open_shortcuts)
    window.set_presenter(presenter)
    presenter.on_opened()
    window.show()
    if settings.notice:
        window.show_message(settings.notice)
    app.aboutToQuit.connect(lambda: health.mark_healthy(kelid.__version__))     # a clean quit is not a crash
    QTimer.singleShot(15000, lambda: health.mark_healthy(kelid.__version__))    # the window stayed up: healthy
    if restored is not None:
        bp_update.show_notice(f"The updated version kept failing to start, so Kelid {restored[1]} was restored. It is used from the next start.")
    bp_update.on_startup()                      # a request only if the user opted in and a day has passed
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
