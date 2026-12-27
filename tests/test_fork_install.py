"""The installer may update compatible settings, never chat history or unrelated installations."""
import json
import os
from pathlib import Path
import runpy
import subprocess

import pytest


ROOT = Path(__file__).resolve().parents[1]
INSTALLER = ROOT / "scripts" / "install-fork.py"


def test_fork_readme_points_to_the_installer_and_upstream_guide():
    readme = (ROOT / "README.md").read_text(encoding="utf-8")
    assert "[Оригинальный README](README.orig.md)" in readme
    assert (ROOT / "README.orig.md").is_file()
    assert "https://raw.githubusercontent.com/evrytests-maker/FreeHand/main/scripts/install-fork.py" in readme
    assert "cache_instructions" in readme


def test_enable_cache_preserves_profile_and_backs_up_settings_once(tmp_path, monkeypatch):
    home = tmp_path / "existing profile"
    monkeypatch.setenv("FREEHAND_HOME", str(home))
    chat = home / "sessions" / "one" / "transcript.json"
    chat.parent.mkdir(parents=True)
    files = {chat: b'{"items":[]}', chat.with_name("config.json"): b'{"model":"test"}',
             home / "history": b"prior commands", home / "auth.json": b"{}", home / "workbench.sqlite3": b"fixture"}
    for path, data in files.items():
        path.write_bytes(data)
    old = {"model": "gpt-6.2-sol", "cache_instructions": False, "projects": {"тест": {"trusted": True}},
           "active_connection": "one", "connections": {"one": {"config": {"model": "other"}}}}
    original = json.dumps(old, ensure_ascii=False).encode() + b"\n"
    config = home / "config.json"
    config.write_bytes(original)
    enable = runpy.run_path(str(INSTALLER))["enable_cache"]
    enable()
    enable()
    assert json.loads(config.read_bytes()) == {**old, "cache_instructions": True}
    backup, = home.glob("config.before-fork-*.bak")
    assert backup.read_bytes() == original
    if os.name != "nt":
        assert not backup.stat().st_mode & 0o077
    for path, data in files.items():
        assert path.read_bytes() == data


@pytest.mark.parametrize("case", ["invalid", "unmanaged", "nested", "install_error"])
def test_install_failure_does_not_change_the_profile(tmp_path, monkeypatch, case):
    home = tmp_path / "profile" if case != "nested" else tmp_path / "tools" / "freehand-ai" / "profile"
    home.mkdir(parents=True)
    monkeypatch.setenv("FREEHAND_HOME", str(home))
    config = home / "config.json"
    initial = b"{" if case == "invalid" else b'{"model":"gpt-6.3-astra"}'
    config.write_bytes(initial)
    installer = runpy.run_path(str(INSTALLER))
    monkeypatch.setattr(installer["shutil"], "which",
                        lambda cmd: cmd if cmd != "freehand" or case == "unmanaged" else None)
    monkeypatch.setattr(subprocess, "check_output",
                        lambda args, **kw: str(tmp_path / ("bin" if "--bin" in args else "tools")))

    def fail(args, **kw):
        assert case == "install_error" and args[:3] == ["uv", "tool", "install"]
        raise subprocess.CalledProcessError(1, args)

    monkeypatch.setattr(subprocess, "run", fail)
    with pytest.raises(subprocess.CalledProcessError if case == "install_error" else ValueError):
        installer["install"]()
    assert config.read_bytes() == initial
    assert not list(home.glob("config.before-fork-*.bak"))


def test_existing_chats_get_cache_even_if_global_setting_is_already_on(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEHAND_HOME", str(tmp_path))
    profile = tmp_path / "config.json"
    profile.write_bytes(b'{"cache_instructions":true}')
    examples = [("gpt-6.3-astra", "chatgpt"), ("gpt-6.2-astra", "api_key"), ("gpt-6.2-sol", "auto")]
    configs = {}
    for model, auth in examples:
        d = tmp_path / "sessions" / model
        d.mkdir(parents=True)
        data = {"model": model, "auth": auth, "api_base": "https://api.openai.com/v1/", "extra": ["тест"]}
        raw = json.dumps(data, ensure_ascii=False).encode() + b"\n"
        (d / "config.json").write_bytes(raw)
        (d / "transcript.json").write_bytes(b"never rewrite me")
        configs[model] = raw
    enable = runpy.run_path(str(INSTALLER))["enable_cache"]
    enable()
    enable()
    assert profile.read_bytes() == b'{"cache_instructions":true}'
    assert not list(tmp_path.glob("config.before-fork-*.bak"))
    backup, = tmp_path.glob("session-configs-*")
    for model, raw in configs.items():
        folder = tmp_path / "sessions" / model
        assert json.loads((folder / "config.json").read_bytes()) == dict(json.loads(raw), cache_instructions=True)
        assert (backup / model / "config.json").read_bytes() == raw
        assert (folder / "transcript.json").read_bytes() == b"never rewrite me"
    if os.name != "nt":
        assert not backup.stat().st_mode & 0o077


def test_skip_unsupported_sessions_and_retry_busy_ones(tmp_path, monkeypatch):
    from freehand import session

    monkeypatch.setenv("FREEHAND_HOME", str(tmp_path))
    root = tmp_path / "sessions"
    examples = [{"model": "other"}, {"cache_instructions": False}, {"cache_instructions": True},
                {"provider": "openai-chat"}, {"gateway": {"api_base": "https://example.invalid"}},
                {"api_base": "https://example.invalid"}, {"accounts": {"gpt-": "team"}},
                {"reasoning_effort": "persistent"}, {"auth": "none"}]
    original = {}
    for i, overrides in enumerate(examples):
        original[str(i)] = json.dumps({"model": "gpt-6.3-astra", **overrides}).encode()
    original.update(bad=b"{", busy=b'{"model":"gpt-6.3-astra"}', trash=b'{"model":"gpt-6.2-sol"}')
    for name, raw in original.items():
        (root / name).mkdir(parents=True)
        (root / name / "config.json").write_bytes(raw)
    (root / "trash" / session.TRASHED_AT).touch()
    enable = runpy.run_path(str(INSTALLER))["enable_cache"]
    with session.locked(root / "busy"):
        enable()
    for name, raw in original.items():
        assert (root / name / "config.json").read_bytes() == raw
    assert not list(tmp_path.glob("session-configs-*"))
    enable()
    assert json.loads((root / "busy" / "config.json").read_bytes())["cache_instructions"] is True


@pytest.mark.skipif(os.name == "nt", reason="symlink creation may require elevated privileges on Windows")
def test_installer_does_not_follow_session_links(tmp_path, monkeypatch):
    monkeypatch.setenv("FREEHAND_HOME", str(tmp_path))
    root = tmp_path / "sessions"
    (root / "linked-file").mkdir(parents=True)
    target = tmp_path / "other"
    target.mkdir()
    config = target / "config.json"
    config.write_bytes(b'{"model":"gpt-6.3-astra"}')
    (root / "linked-folder").symlink_to(target, target_is_directory=True)
    (root / "linked-file" / "config.json").symlink_to(config)
    runpy.run_path(str(INSTALLER))["enable_cache"]()
    assert (root / "linked-file" / "config.json").is_symlink()
    assert config.read_bytes() == b'{"model":"gpt-6.3-astra"}'
    assert not list(tmp_path.glob("session-configs-*"))
