"""Architecture rules (ADR-0017/0019, standing view/presenter rule). Static checks plus a runtime import test."""
import ast
import subprocess
import sys
from pathlib import Path

SRC = Path(__file__).resolve().parents[1] / "src" / "kelid"
UI = SRC / "ui"
# views without a presenter of their own (a plain widget or helper, not a window or dialog)
NO_PRESENTER = {"theme", "layout", "keytree", "paged_table_view", "value_panel_widgets"}


def _imports(path: Path) -> set[str]:
    out = set()
    for n in ast.walk(ast.parse(path.read_text())):
        if isinstance(n, ast.Import):
            out |= {a.name for a in n.names}
        elif isinstance(n, ast.ImportFrom) and n.module:
            out.add(n.module)
            out |= {f"{n.module}.{a.name}" for a in n.names}
    return out


def test_presenters_import_no_qt_and_no_views():
    bad = []
    for f in UI.glob("*_presenter.py"):
        for m in _imports(f):
            if m.split(".")[0] in ("PySide6", "shiboken6") or m.endswith("_view") or "_view." in m:
                bad.append(f"{f.name} imports {m}")
    assert not bad, "\n".join(bad)


def test_domain_and_services_do_not_import_ui():
    bad = []
    for d in ("domain", "services"):
        for f in (SRC / d).glob("*.py"):
            for m in _imports(f):
                if m.startswith("kelid.ui") or m.split(".")[0] in ("PySide6", "shiboken6"):
                    bad.append(f"{d}/{f.name} imports {m}")
    assert not bad, "\n".join(bad)


def test_every_view_has_a_presenter():
    missing = [f.name for f in UI.glob("*_view.py")
               if f.stem[:-5] not in NO_PRESENTER and not (UI / f"{f.stem[:-5]}_presenter.py").exists()]
    assert not missing, f"views without a presenter: {missing}"


def test_only_the_session_sends_commands():
    """Only the session and its helpers may call execute_command / pipeline / eval."""
    allowed = {"session.py", "session_writes.py", "write_executor.py", "console_session.py"}   # the console is the one other command path (ADR-0025)
    bad = []
    for f in SRC.rglob("*.py"):
        if f.name in allowed:
            continue
        for n in ast.walk(ast.parse(f.read_text())):
            if isinstance(n, ast.Attribute) and n.attr in ("execute_command", "pipeline", "eval", "evalsha"):
                bad.append(f"{f.relative_to(SRC)}:{n.lineno} uses .{n.attr}")
    assert not bad, "\n".join(bad)


def test_presenters_import_without_pyside():
    """Runtime check (catches transitive imports): import every presenter with PySide6 blocked."""
    mods = [f"kelid.ui.{f.stem}" for f in UI.glob("*_presenter.py")]
    code = ("import sys\nfor n in ('PySide6','shiboken6'): sys.modules[n]=None\n"
            f"import importlib\nfor m in {mods!r}: importlib.import_module(m)\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                       env={"PYTHONPATH": str(SRC.parent), "PATH": ""})
    assert r.returncode == 0, r.stderr[-800:]


def test_only_connection_owners_use_send_command():
    """The console (any command) and the Pub/Sub reader (gated) own their connections; nothing else writes commands."""
    allowed = {"console_session.py", "pubsub_session.py", "observed_connection.py"}
    bad = [f"{f.relative_to(SRC)}:{n.lineno}" for f in SRC.rglob("*.py") if f.name not in allowed
           for n in ast.walk(ast.parse(f.read_text())) if isinstance(n, ast.Attribute) and n.attr == "send_command"]
    assert not bad, "\n".join(bad)
