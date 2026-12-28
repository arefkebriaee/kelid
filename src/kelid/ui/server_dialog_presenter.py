"""Presenter for the Add/Edit server dialog. Never touches widgets: it only calls view methods."""
from __future__ import annotations

from dataclasses import dataclass, field, replace
from typing import Callable, Protocol
from urllib.parse import quote

from kelid.domain.profile import ENV_TAGS, RESP_MODES, ConnectionProfile
from kelid.domain.ssh import MAX_HOPS, SSH_AUTHS, SshHop, secret_key
from kelid.domain.safety import DEFAULT_DANGEROUS, dangerous_text, effective_dangerous, parse_dangerous
from kelid.domain.url import UrlError, parse_redis_url
from kelid.services.connection_tester import TestResult, test_connection
from kelid.services.profile_store import ProfileStore
from kelid.services.secret_store import SecretStore, SecretStoreError

# run_async(fn, on_done): runs fn off the UI thread, calls on_done(result) on the UI thread.
RunAsync = Callable[[Callable[[], object], Callable[[object], None]], None]


@dataclass
class SshHopForm:
    """One more SSH server in the chain (the first one is edited by the flat ssh_* fields of ServerForm)."""
    host: str = ""
    port: str = "22"
    user: str = ""
    auth: str = "key"
    key_path: str = ""
    secret: str = ""               # as typed; saved to the keyring only
    origin: int | None = None      # index of this hop in the stored profile (None = new): tells which saved secret is its own
    saved: bool = False            # a secret of the same kind is already in the keychain (the view shows a hint)


@dataclass
class ServerForm:
    """Raw values as typed in the view (all strings/bools)."""
    name: str = ""
    host: str = "127.0.0.1"
    port: str = "6379"
    db: str = "0"
    username: str = ""
    password: str = ""
    env: str = "local"
    preview_writes: bool = True
    color: str = ""
    connect_timeout: str = "10"
    command_timeout: str = "30"
    tls: bool = False
    tls_ca_file: str = ""
    tls_cert_file: str = ""
    tls_key_file: str = ""
    tls_server_name: str = ""
    tls_skip_verify: bool = False
    resp: str = "auto"
    dangerous: str = ""            # the console guard list, one command per line; "" is filled with the default on open
    ssh: bool = False              # connect through an SSH server (ADR-0028); the form edits the first hop
    ssh_host: str = ""
    ssh_port: str = "22"
    ssh_user: str = ""
    ssh_auth: str = "key"          # key | agent | password
    ssh_key_path: str = ""
    ssh_secret: str = ""           # the SSH password or key passphrase as typed; saved to the keyring only, never to the profile
    ssh_more: list[SshHopForm] = field(default_factory=list)    # jump chain: the servers reached through the one before


class ServerDialogView(Protocol):
    def set_title(self, text: str) -> None: ...
    def set_form(self, form: ServerForm) -> None: ...
    def get_form(self) -> ServerForm: ...
    def set_password_placeholder(self, text: str) -> None: ...
    def show_field_errors(self, errors: dict[str, str]) -> None: ...
    def show_url_error(self, message: str) -> None: ...
    def set_url(self, text: str) -> None: ...
    def set_tls_fields_enabled(self, enabled: bool) -> None: ...
    def set_skip_verify_warning_visible(self, visible: bool) -> None: ...
    def set_ssh_fields_enabled(self, enabled: bool) -> None: ...
    def set_ssh_auth_fields(self, auth: str) -> None: ...                 # shows the key file row and names the secret field
    def set_ssh_secret_placeholder(self, text: str) -> None: ...
    def set_ssh_more(self, hops: list[SshHopForm]) -> None: ...           # rebuilds the rows of the jump servers
    def set_ssh_more_auth_fields(self, index: int, auth: str) -> None: ...
    def set_ssh_add_enabled(self, enabled: bool) -> None: ...
    def show_status(self, text: str, kind: str) -> None: ...  # kind: info|ok|error
    def set_busy(self, busy: bool) -> None: ...
    def close_dialog(self, accepted: bool) -> None: ...


URL_MASK = "*****"


def masked_url(parsed, password: str) -> str:
    auth = quote(parsed.username, safe="")
    if password:
        auth += ":" + URL_MASK
    scheme = "rediss" if parsed.tls else "redis"
    host = f"[{parsed.host}]" if ":" in parsed.host else parsed.host
    return f"{scheme}://{auth + '@' if auth else ''}{host}:{parsed.port}/{parsed.db}"


def _num(text: str, name: str, lo: float, hi: float, errors: dict, integer=True):
    try:
        value = int(text) if integer else float(text)
    except ValueError:
        errors[name] = "Enter a number"
        return None
    if not lo <= value <= hi:
        errors[name] = f"Must be between {lo:g} and {hi:g}"
        return None
    return value


def validate(form: ServerForm) -> tuple[ConnectionProfile | None, dict[str, str]]:
    errors: dict[str, str] = {}
    if not form.name.strip():
        errors["name"] = "Name is required"
    if not form.host.strip():
        errors["host"] = "Host is required"
    port = _num(form.port, "port", 1, 65535, errors)
    db = _num(form.db, "db", 0, 65535, errors)
    ct = _num(form.connect_timeout, "connect_timeout", 0.1, 600, errors, integer=False)
    mt = _num(form.command_timeout, "command_timeout", 0.1, 3600, errors, integer=False)
    if form.env not in ENV_TAGS:
        errors["env"] = "Unknown environment"
    if form.resp not in RESP_MODES:
        errors["resp"] = "Unknown protocol"
    color = form.color.strip()
    if color and not (len(color) == 7 and color[0] == "#" and all(c in "0123456789abcdefABCDEF" for c in color[1:])):
        errors["color"] = "Use #RRGGBB"
    if bool(form.tls_cert_file.strip()) != bool(form.tls_key_file.strip()):
        errors["tls_cert_file"] = "Client certificate and key must be set together"
    entries, bad = parse_dangerous(form.dangerous)
    if bad:
        errors["dangerous"] = bad[0]
    hops: list[SshHop] = []
    if form.ssh:
        rows = [("ssh_", form.ssh_host, form.ssh_port, form.ssh_user, form.ssh_auth, form.ssh_key_path)]
        rows += [(f"ssh_more.{i}.", m.host, m.port, m.user, m.auth, m.key_path) for i, m in enumerate(form.ssh_more)]
        if len(rows) > MAX_HOPS:
            errors["ssh_host"] = f"A chain can have at most {MAX_HOPS} SSH servers"
        ok = True
        built: list[SshHop] = []
        for pre, host, port_text, user, auth, key_path in rows:
            bad = len(errors)
            if not host.strip():
                errors[pre + "host"] = "SSH host is required"
            port_n = _num(port_text, pre + "port", 1, 65535, errors)
            if not user.strip():
                errors[pre + "user"] = "SSH user is required"
            if auth not in SSH_AUTHS:
                errors[pre + "auth"] = "Unknown SSH authentication"
            elif auth == "key" and not key_path.strip():
                errors[pre + "key_path"] = "Choose the private key file"
            if len(errors) != bad:
                ok = False
                continue
            built.append(SshHop(host=host.strip(), port=port_n, user=user.strip(), auth=auth,
                                key_path=key_path.strip() if auth == "key" else ""))
        if ok:
            seen = [(h.host.lower(), h.port) for h in built]
            if len(set(seen)) != len(seen):
                errors["ssh_host"] = "The chain visits the same SSH server twice"
            else:
                hops = built
    if errors:
        return None, errors
    # the default list is stored as "no list", so a later default (new commands) reaches profiles that never changed it
    same = effective_dangerous(entries) == DEFAULT_DANGEROUS
    return ConnectionProfile(
        dangerous_commands=None if same else entries,
        name=form.name.strip(), host=form.host.strip(), port=port, db=db,
        username=form.username.strip(), env=form.env, preview_writes=form.preview_writes,
        connect_timeout=ct, command_timeout=mt, color=color.upper(),
        tls=form.tls, tls_ca_file=form.tls_ca_file.strip(), tls_cert_file=form.tls_cert_file.strip(),
        tls_key_file=form.tls_key_file.strip(), tls_server_name=form.tls_server_name.strip(),
        tls_skip_verify=form.tls and form.tls_skip_verify, resp=form.resp, ssh=hops,
    ), errors


def form_from_profile(p: ConnectionProfile) -> ServerForm:
    hop = p.ssh[0] if p.ssh else None
    return ServerForm(
        ssh=hop is not None, ssh_host=hop.host if hop else "", ssh_port=str(hop.port) if hop else "22",
        ssh_user=hop.user if hop else "", ssh_auth=hop.auth if hop else "key", ssh_key_path=hop.key_path if hop else "",
        ssh_more=[SshHopForm(host=h.host, port=str(h.port), user=h.user, auth=h.auth, key_path=h.key_path, origin=i + 1,
                             saved=h.has_secret) for i, h in enumerate(p.ssh[1:])],
        name=p.name, host=p.host, port=str(p.port), db=str(p.db), username=p.username,
        password="", env=p.env, preview_writes=p.preview_writes, color=p.color,
        connect_timeout=f"{p.connect_timeout:g}", command_timeout=f"{p.command_timeout:g}",
        tls=p.tls, tls_ca_file=p.tls_ca_file, tls_cert_file=p.tls_cert_file,
        tls_key_file=p.tls_key_file, tls_server_name=p.tls_server_name,
        tls_skip_verify=p.tls_skip_verify, resp=p.resp, dangerous=dangerous_text(p.dangerous_commands),
    )


class ServerDialogPresenter:
    def __init__(self, view: ServerDialogView, store: ProfileStore, secrets: SecretStore,
                 run_async: RunAsync, profile: ConnectionProfile | None = None,
                 on_saved: Callable[[ConnectionProfile], None] | None = None,
                 tester: Callable[..., TestResult] = test_connection,     # tester(profile, password, ssh_secrets)
                 forget_host_keys: Callable[[str, int], int] | None = None):       # (host, port) -> keys removed
        self._view = view
        self._store = store
        self._secrets = secrets
        self._run_async = run_async
        self._editing = profile
        self._on_saved = on_saved
        self._tester = tester
        self._forget = forget_host_keys
        self._busy = False

    # ---- events from the view -------------------------------------------------
    def on_opened(self) -> None:
        v = self._view
        if self._editing is None:
            v.set_title("Add server")
            form = ServerForm(dangerous=dangerous_text(None))
        else:
            v.set_title(f"Edit server: {self._editing.name}")
            form = form_from_profile(self._editing)
            if self._editing.has_password:
                v.set_password_placeholder("Saved in keychain. Leave empty to keep it")
        v.set_form(form)
        self._sync_tls(form)
        self._sync_ssh(form)

    def on_tls_toggled(self, enabled: bool) -> None:
        self._sync_tls(replace(self._view.get_form(), tls=enabled))

    def on_forget_host_keys_clicked(self) -> None:
        """Drop the trusted keys of this server's SSH hosts, so Kelid asks again (a server was rebuilt, its key replaced)."""
        v = self._view
        form = v.get_form()
        hosts: list[tuple[str, int]] = []
        try:
            for host, port in [(form.ssh_host, form.ssh_port)] + [(m.host, m.port) for m in form.ssh_more]:
                if host.strip():
                    hosts.append((host.strip(), int(port)))
        except ValueError:
            v.show_status("Enter a valid SSH port first.", "error")
            return
        if not hosts or self._forget is None:
            v.show_status("There is no SSH server to forget.", "info")
            return
        try:
            removed = sum(self._forget(h, p) for h, p in hosts)
        except OSError as exc:
            v.show_status(f"Could not update the trusted host keys file: {exc}", "error")
            return
        names = ", ".join(f"{h}:{p}" for h, p in hosts)
        v.show_status(f"Forgot {removed} trusted key(s) for {names}. Kelid asks again the next time it connects."
                      if removed else f"No trusted key was saved for {names}.", "ok" if removed else "info")

    def on_ssh_toggled(self, enabled: bool) -> None:
        self._sync_ssh(replace(self._view.get_form(), ssh=enabled))

    def on_ssh_auth_changed(self, auth: str) -> None:
        self._sync_ssh(replace(self._view.get_form(), ssh_auth=auth))

    def on_ssh_add_hop_clicked(self) -> None:
        form = self._view.get_form()
        if 1 + len(form.ssh_more) >= MAX_HOPS:
            return
        self._view.set_ssh_more([*form.ssh_more, SshHopForm()])
        self._sync_ssh(replace(form, ssh_more=[*form.ssh_more, SshHopForm()]))

    def on_ssh_remove_hop_clicked(self, index: int) -> None:
        form = self._view.get_form()
        if not 0 <= index < len(form.ssh_more):
            return
        rest = form.ssh_more[:index] + form.ssh_more[index + 1:]
        self._view.set_ssh_more(rest)
        self._sync_ssh(replace(form, ssh_more=rest))

    def on_ssh_more_auth_changed(self, index: int, auth: str) -> None:
        self._view.set_ssh_more_auth_fields(index, auth)

    def on_skip_verify_toggled(self, checked: bool) -> None:
        self._view.set_skip_verify_warning_visible(checked)

    def on_url_pasted(self, text: str) -> None:
        if not text.strip():
            self._view.show_url_error("")
            return
        try:
            parsed = parse_redis_url(text)
        except UrlError as exc:
            self._view.show_url_error(str(exc))
            return
        current = self._view.get_form()
        password = current.password if parsed.password == URL_MASK else parsed.password
        form = replace(current, host=parsed.host, port=str(parsed.port),
                       db=str(parsed.db), username=parsed.username, password=password,
                       tls=parsed.tls)
        self._view.show_url_error("")
        self._view.set_form(form)
        # keep the URL visible, but never show the password in it
        self._view.set_url(masked_url(parsed, form.password))
        self._sync_tls(form)

    def on_test_clicked(self) -> None:
        if self._busy:
            return
        form = self._view.get_form()
        profile, errors = validate(form)
        self._view.show_field_errors(errors)
        if profile is None:
            self._view.show_status(errors.get("dangerous") or "Fix the highlighted fields first", "error")
            return
        password = form.password or self._stored_password()
        ssh_secrets = self._ssh_secrets(profile, form) if profile.ssh else []
        self._set_busy(True)
        self._view.show_status("Testing connection…", "info")
        self._run_async(lambda: self._tester(profile, password, ssh_secrets), self._on_test_done)

    def on_save_clicked(self) -> None:
        if self._busy:
            return
        form = self._view.get_form()
        profile, errors = validate(form)
        self._view.show_field_errors(errors)
        if profile is None:
            self._view.show_status(errors.get("dangerous") or "Fix the highlighted fields first", "error")
            return
        if self._editing is not None:
            profile.id = self._editing.id
            profile.has_password = self._editing.has_password
            profile.hidden_dbs = list(self._editing.hidden_dbs)     # chosen in the Databases dialog, not here
        try:
            if form.password:
                self._secrets.set(profile.id, form.password)
                profile.has_password = True
            self._save_ssh_secret(profile, form)
            self._store.upsert(profile)
        except SecretStoreError as exc:
            self._view.show_status(str(exc), "error")
            return
        except OSError as exc:
            self._view.show_status(f"Could not save the server: {exc}", "error")
            return
        if self._on_saved:
            self._on_saved(profile)
        self._view.close_dialog(True)

    def on_dangerous_reset(self) -> None:
        self._view.set_form(replace(self._view.get_form(), dangerous=dangerous_text(None)))
        self._sync_tls(self._view.get_form())

    def on_cancel_clicked(self) -> None:
        self._view.close_dialog(False)

    # ---- internals ------------------------------------------------------------
    def _on_test_done(self, result: object) -> None:
        self._set_busy(False)
        if isinstance(result, TestResult):
            text = result.summary + (f"\nServer said: {result.detail}" if result.detail and result.detail not in result.summary else "")
            self._view.show_status(text, "ok" if result.ok else "error")
        else:  # the worker raised
            self._view.show_status(f"Test failed unexpectedly: {result}", "error")

    def _set_busy(self, busy: bool) -> None:
        self._busy = busy
        self._view.set_busy(busy)

    def _sync_ssh(self, form: ServerForm) -> None:
        v = self._view
        v.set_ssh_fields_enabled(form.ssh)
        v.set_ssh_auth_fields(form.ssh_auth)
        for i, m in enumerate(form.ssh_more):
            v.set_ssh_more_auth_fields(i, m.auth)
        v.set_ssh_add_enabled(form.ssh and 1 + len(form.ssh_more) < MAX_HOPS)
        old = self._editing.ssh[0] if self._editing is not None and self._editing.ssh else None
        kept = old is not None and old.has_secret and old.auth == form.ssh_auth
        v.set_ssh_secret_placeholder("Saved in keychain. Leave empty to keep it" if kept else "")

    def _old_hop(self, origin: int | None) -> SshHop | None:
        old = self._editing.ssh if self._editing is not None else []
        return old[origin] if origin is not None and 0 <= origin < len(old) else None

    def _typed_and_origins(self, profile: ConnectionProfile, form: ServerForm) -> list[tuple[str, int | None]]:
        """For each hop of the new chain: the secret as typed ("" = none) and the index of the stored hop it came from."""
        pairs = [(form.ssh_secret, 0 if self._editing is not None and self._editing.ssh else None)]
        pairs += [(m.secret, m.origin) for m in form.ssh_more]
        return pairs[:len(profile.ssh)]

    def _kept_secret(self, hop: SshHop, origin: int | None) -> str | None:
        """The saved secret of the stored hop this one came from, if it is still the same kind of secret."""
        prev = self._old_hop(origin)
        if prev is None or not prev.has_secret or prev.auth != hop.auth or hop.auth == "agent":
            return None
        try:
            return self._secrets.get(secret_key(self._editing.id, origin))
        except SecretStoreError:
            return None

    def _ssh_secrets(self, profile: ConnectionProfile, form: ServerForm) -> list[str | None]:
        """What each hop will log in with now: what was typed, else what is saved."""
        return [(typed or self._kept_secret(hop, origin)) or None
                for hop, (typed, origin) in zip(profile.ssh, self._typed_and_origins(profile, form))]

    def _save_ssh_secret(self, profile: ConnectionProfile, form: ServerForm) -> None:
        """Keep the keyring in step with the chain. The profile only records whether a secret exists (has_secret)."""
        old = list(self._editing.ssh) if self._editing is not None else []
        values = self._ssh_secrets(profile, form)             # read every secret to keep before any entry is rewritten
        for hop, value in zip(profile.ssh, values):
            hop.has_secret = bool(value) and hop.auth != "agent"
        if profile.ssh and profile.ssh[0].auth == "agent":
            values[0] = None
        for i, (hop, value) in enumerate(zip(profile.ssh, values)):
            if hop.auth == "agent":
                value = None
            if value:
                self._secrets.set(secret_key(profile.id, i), value)
        for j, prev in enumerate(old):
            if prev.has_secret and not (j < len(profile.ssh) and profile.ssh[j].has_secret):
                self._secrets.delete(secret_key(profile.id, j))

    def _sync_tls(self, form: ServerForm) -> None:
        self._view.set_tls_fields_enabled(form.tls)
        self._view.set_skip_verify_warning_visible(form.tls and form.tls_skip_verify)

    def _stored_password(self) -> str | None:
        if self._editing is not None and self._editing.has_password:
            try:
                return self._secrets.get(self._editing.id)
            except SecretStoreError:
                return None
        return None
