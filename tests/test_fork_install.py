"""The fork installer must not migrate old sessions or replace an unrelated CLI."""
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
