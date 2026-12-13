"""S5 automated checks (success criteria of the plan). Uses isolated subprocesses; the desktop test
only touches service 'kelid-spike-s5' entries it creates and deletes. Run: ../.venv/bin/python -m pytest -q test_s5.py"""
import json, os, shutil, sys, tempfile, pathlib
import pytest

HERE = pathlib.Path(__file__).parent
sys.path.insert(0, str(HERE))
import s5_nobackend as nb  # noqa: E402


def scen(name, probe=False):
    nb.ARGS[:] = ["--probe"] if probe else []
    nb.CARGS = " ".join(nb.ARGS)
    tmp = tempfile.mkdtemp(prefix="kelid-s5-")
    try:
        return nb.SCEN[name](tmp)
    finally:
        nb.reap(tmp)
        shutil.rmtree(tmp, ignore_errors=True)


NO_BACKEND = ["container_env", "dbus_unset_but_runtime_dir_set", "dbus_invalid_path", "dbus_garbage_address",
              "dbus_stale_socket", "dbus_wedged_daemon", "dbus_up_no_secret_service", "fail_backend_explicit"]


@pytest.mark.parametrize("name", NO_BACKEND)
def test_no_backend_is_clean_detectable_exception_not_hang(name):
    r = scen(name)
    assert r["outcome"] == "exited" and r["seconds"] < 10
    steps = r["result"]["steps"]
    assert steps["set"]["ok"] is False
    assert steps["set"]["exc"]["type"] == "keyring.errors.NoKeyringError"
    assert "KeyringError" in steps["set"]["exc"]["mro"]


@pytest.mark.parametrize("name", NO_BACKEND)
def test_probe_reports_no_backend(name):
    r = scen(name, probe=True)
    assert r["result"]["probe_status"] == "no_backend"


def test_null_backend_silently_discards_which_is_why_backends_are_pinned():
    r = scen("null_backend_explicit")
    steps = r["result"]["steps"]
    assert steps["set"]["ok"] and steps["get"]["ok"] and steps["get"]["value_matches"] is False


def test_locked_without_prompt_ui_fails_cleanly():
    r = scen("gnome_keyring_locked_no_prompt_ui")
    exc = r["result"]["steps"]["set"]["exc"]
    assert exc["type"] == "keyring.errors.InitError" and "Prompt dismissed" in exc["msg"]


def test_headless_recipe_unlock_via_stdin_works():
    r = scen("gnome_keyring_unlocked_via_stdin")
    s = r["result"]["steps"]
    assert s["set"]["ok"] and s["get"]["value_matches"] and s["delete"]["ok"] and s["gone_after"] is True


def test_wedged_service_hangs_raw_call_but_probe_times_out():
    r = scen("gnome_keyring_wedged_sigstop", probe=True)
    out = "\n".join(r["stdout"])
    assert '"probe_status": "available"' in out and '"probe_status": "unresponsive"' in out


@pytest.mark.skipif("DBUS_SESSION_BUS_ADDRESS" not in os.environ, reason="no desktop session")
def test_desktop_probe_available():
    from secret_probe import probe, Status
    r = probe(10)
    assert r.status == Status.AVAILABLE, r
