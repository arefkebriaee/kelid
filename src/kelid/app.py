"""Composition root."""
from __future__ import annotations

import sys

from PySide6.QtWidgets import QApplication

from kelid.domain.profile import ConnectionProfile
from kelid.services.audit_log import FileAuditSink
from kelid.services.profile_store import ProfileStore
from kelid.services.secret_store import KeyringSecretStore
from kelid.services.session import Session
from kelid.ui.browser_presenter import BrowserPresenter
from kelid.ui.browser_view import BrowserView
from kelid.ui.command_log_presenter import CommandLogPresenter
from kelid.ui.confirm_dialog_presenter import ConfirmDialogPresenter, ConfirmSpec
from kelid.ui.preview_policy import PreviewPolicy
from kelid.ui.conflict_dialog_presenter import ConflictDialogPresenter, ConflictSpec
from kelid.ui.conflict_dialog_view import ConflictDialogView
from kelid.ui.edit_dialog_presenter import EditDialogPresenter
from kelid.ui.edit_dialog_view import EditDialogView
from kelid.ui.field_delete_flow import FieldDeleteFlow
from kelid.ui.bulk_delete_dialog_presenter import BulkDeletePresenter
from kelid.ui.bulk_delete_dialog_view import BulkDeleteDialogView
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
from kelid.ui.server_dialog_view import ServerDialogView
from kelid.ui.theme import QSS
from kelid.ui.value_panel_presenter import ValuePanelPresenter


def main() -> int:
    app = QApplication(sys.argv)
    app.setApplicationName("Kelid")
    app.setStyleSheet(QSS)
    store, secrets, run_async, watch = ProfileStore(), KeyringSecretStore(), QtAsync(), QtWatch()
    scheduler = QtScheduler()
    audit = FileAuditSink(store.path.parent / "audit.log") if hasattr(store, "path") else None
    window = MainWindowView()

    def open_dialog(profile: ConnectionProfile | None, on_saved) -> None:
        view = ServerDialogView(window)
        presenter = ServerDialogPresenter(view, store, secrets, run_async, profile, on_saved)
        view.set_presenter(presenter)
        presenter.on_opened()
        view.exec()

    def ask_confirm(spec: ConfirmSpec, on_accepted) -> None:
        view = ConfirmDialogView(window)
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
        session = Session(profile, pw, scheduler=scheduler, audit=audit)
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
            ev = EditDialogView(window)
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

        bp = BrowserPresenter(view, session, watch, profile, events, vp, lp, scheduler,
                              editor=edit, key_ops=key_op, bulk=bulk)
        view.set_presenter(bp)
        window.add_panel(profile.id, view)
        bp.on_opened()
        return bp

    def open_guide() -> None:
        view = GuideView(window)
        gp = GuidePresenter(view)
        view.set_presenter(gp)
        gp.on_opened()
        view.exec()

    presenter = MainWindowPresenter(window, store, secrets, open_dialog, open_browser, open_guide)
    window.set_presenter(presenter)
    presenter.on_opened()
    window.show()
    return app.exec()


if __name__ == "__main__":
    raise SystemExit(main())
