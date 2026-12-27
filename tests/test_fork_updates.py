"""No network, package operations or real user settings in fork update tests."""
from __future__ import annotations

import io
import json
from pathlib import Path
import runpy
import subprocess
import sys

import pytest

from freehand import fork_updates as fork, session, updates

SHA = "4" * 40


@pytest.fixture
def installed(tmp_path, isolated_home, monkeypatch):
    monkeypatch.delenv("FREEHAND_NO_UPDATE_CHECK", raising=False)
    prefix = tmp_path / "tools" / "freehand-ai"
    prefix.mkdir(parents=True)
    (prefix / "uv-receipt.toml").touch()
    monkeypatch.setattr(sys, "prefix", str(prefix))
    monkeypatch.setattr(fork.freehand, "__file__", str(prefix / "site-packages" / "freehand" / "__init__.py"))
    origin = {"url": fork.REMOTE + ".git", "vcs_info": {"vcs": "git", "commit_id": SHA, "requested_revision": "main"}}
    dist = type("Dist", (), {"read_text": lambda self, name: json.dumps(origin)})()
    monkeypatch.setattr(fork.metadata, "distribution", lambda name: dist)
    assert fork.installed() == SHA
    return origin


def test_refuse_pinned_other_fork_and_bad_metadata(installed):
    vcs = installed["vcs_info"]
    for rev in (SHA, "feature", "refs/tags/v1", None):
        vcs["requested_revision"] = rev
        assert fork.installed() is None
    vcs["requested_revision"] = "main"
    installed["url"] = "https://github.com/microsoft/FreeHand.git"
    assert fork.installed() is None
    installed.clear()
    assert fork.installed() is None


@pytest.fixture
def fake_uv(monkeypatch, installed):
    prefix = Path(sys.prefix)
    calls = []
    monkeypatch.setattr(fork.shutil, "which", lambda name: str(prefix.parent / "uv"))
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: str(prefix.parent))
    monkeypatch.setattr(subprocess, "run", lambda cmd, **kw: calls.append((cmd, kw)))
    return calls


def publish(monkeypatch, status="ahead"):
    urls = []

    def compare(url, **kwargs):
        urls.append(url)
        return io.BytesIO(json.dumps({"status": status}).encode())

    monkeypatch.setattr(fork.urllib.request, "urlopen", compare)
    thread = updates.check_later()
    assert thread is not None
    thread.join(5)
    assert urls == [f"https://api.github.com/repos/{fork.REPO}/compare/{SHA}...main?per_page=1"]
    assert updates.check_later() is None


def test_auto_upgrade_only_after_last_clean_exit(monkeypatch, fake_uv):
    monkeypatch.setattr(sys, "platform", "linux")
    session.write_settings({"fork_auto_update": True})
    with fork.terminal():
        publish(monkeypatch)
        assert "after the last" in updates.notice()
        with fork.terminal():
            pass
        assert not fake_uv
    assert len(fake_uv) == 1
    cmd, kwargs = fake_uv[0]
    assert cmd[1:] == ["--no-config", "tool", "upgrade", "freehand-ai"]
    assert not Path(kwargs["cwd"]).exists()


@pytest.mark.parametrize("status", ["identical", "behind", "diverged", "invalid"])
def test_only_fast_forward_is_automatic(monkeypatch, fake_uv, status):
    session.write_settings({"fork_auto_update": True})
    with fork.terminal():
        publish(monkeypatch, status)
    assert not fake_uv
    assert bool(updates.notice()) == (status == "diverged")


def test_upgrade_requires_explicit_consent_and_correct_tool_directory(monkeypatch, fake_uv, tmp_path):
    publish(monkeypatch)
    assert "freehand update" in updates.notice()
    for cfg in ({}, {"fork_auto_update": "true"}, {"fork_auto_update": True, "update_check": False}):
        session.write_settings(cfg)
        with fork.terminal():
            pass
    session.write_settings({"fork_auto_update": True})
    with pytest.raises(KeyboardInterrupt), fork.terminal():
        raise KeyboardInterrupt
    monkeypatch.setattr(subprocess, "check_output", lambda *a, **k: str(tmp_path / "different"))
    with fork.terminal():
        pass
    assert not fake_uv


def test_offline_and_disabled(monkeypatch, fake_uv):
    def fail(*args, **kwargs):
        raise OSError("offline")

    session.write_settings({"fork_auto_update": True})
    monkeypatch.setattr(fork.urllib.request, "urlopen", fail)
    with fork.terminal():
        thread = updates.check_later()
        thread.join(5)
    assert not fake_uv and not updates.notice()
    monkeypatch.setenv("FREEHAND_NO_UPDATE_CHECK", "1")
    monkeypatch.setattr(fork, "check_later", lambda *a: pytest.fail("must not check"))
    assert updates.check_later() is None and not updates.notice()


def test_installer_opt_in_preserves_existing_choices(isolated_home):
    enable = runpy.run_path(str(Path(__file__).resolve().parents[1] / "scripts" / "install-fork.py"))["enable_cache"]
    session.write_settings({"cache_instructions": True, "fork_auto_update": False, "model": "custom"})
    enable()
    assert session.read_settings()["fork_auto_update"] is False
    enable(auto_update=True)
    assert session.read_settings() == {"cache_instructions": True, "fork_auto_update": True, "model": "custom"}
    backup, = isolated_home.glob("config.before-fork-*.bak")
    assert json.loads(backup.read_bytes())["fork_auto_update"] is False


def test_windows_waits_for_terminal_exit_and_rechecks_install(monkeypatch, fake_uv):
    from freehand import _win_tool_update as helper

    session.write_settings({"fork_auto_update": True})
    publish(monkeypatch)
    started = []
    monkeypatch.setattr(sys, "platform", "win32")
    monkeypatch.setattr(subprocess, "Popen", lambda args, **kw: started.append(args))
    with fork.terminal():
        pass
    assert not fake_uv
    args, = started
    assert args[:2] == [sys._base_executable, "-I"] and args[-1] == SHA
    prefix = Path(args[-2])
    data = prefix / "Lib" / "site-packages" / "freehand_ai-0.2.0.dist-info" / "direct_url.json"
    data.parent.mkdir(parents=True, exist_ok=True)
    monkeypatch.setattr(helper, "wait_for_exit", lambda pid: True)
    monkeypatch.setattr(helper.time, "sleep", lambda seconds: None)
    monkeypatch.setattr(sys, "path", list(sys.path))
    data.write_text(json.dumps({"vcs_info": {"commit_id": "5" * 40}}))
    helper.upgrade(10, args[-3], prefix, SHA)
    assert not fake_uv
    data.write_text(json.dumps({"vcs_info": {"commit_id": SHA}}))
    helper.upgrade(10, args[-3], prefix, SHA)
    assert fake_uv[0][0][1:] == ["--no-config", "tool", "upgrade", "freehand-ai"]


def test_long_session_rechecks_before_exit(monkeypatch, fake_uv):
    monkeypatch.setattr(sys, "platform", "linux")
    session.write_settings({"fork_auto_update": True})
    requests = []

    def compare(*args, **kwargs):
        requests.append(1)
        return io.BytesIO(json.dumps({"status": "identical" if len(requests) == 1 else "ahead"}).encode())

    monkeypatch.setattr(fork.urllib.request, "urlopen", compare)
    with fork.terminal():
        thread = updates.check_later()
        thread.join(5)
        current = fork.time.time()
        monkeypatch.setattr(fork.time, "time", lambda: current + fork.INTERVAL + 1)
    assert len(requests) == 2 and len(fake_uv) == 1
