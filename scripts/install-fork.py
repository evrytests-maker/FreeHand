"""Install the fork with uv and enable instruction caching for new sessions. Never migrate session files."""
from __future__ import annotations

import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile


SOURCE = "git+https://github.com/evrytests-maker/FreeHand.git@main"


def check_config(path: Path) -> None:
    if path.is_symlink():
        raise ValueError(f"{path} is a symlink. Install manually to keep the link intact.")
    if path.exists() and not isinstance(json.loads(path.read_text(encoding="utf-8")), dict):
        raise ValueError(f"Expected a JSON object in {path}.")


def enable_cache() -> None:
    # Use the installed package's lock and atomic writer, without re-syncing unrelated connection settings.
    from freehand import session

    if "cache_instructions" not in session.USER_SETTINGS:
        raise ValueError("The installed FreeHand does not support cache_instructions. Settings left untouched.")
    with session._settings_lock():
        path = session.settings_path()
        check_config(path)
        settings = session.read_settings()
        if settings.get("cache_instructions") is True:
            return
        if path.exists():
            with tempfile.NamedTemporaryFile(dir=path.parent, prefix="config.before-fork-", suffix=".bak",
                                             delete=False) as backup:
                backup.write(path.read_bytes())
                backup.flush()
                os.fsync(backup.fileno())
            print(f"Settings backup: {backup.name}")
        settings["cache_instructions"] = True
        session.write_settings(settings)


def install() -> None:
    if not shutil.which("uv") or not shutil.which("git"):
        raise ValueError("Install uv and Git first: https://docs.astral.sh/uv/getting-started/installation/")
    home = Path(os.environ.get("FREEHAND_HOME") or Path.home() / ".freehand").resolve()
    tool = Path(subprocess.check_output(["uv", "tool", "dir"], text=True).strip()) / "freehand-ai"
    bin_dir = Path(subprocess.check_output(["uv", "tool", "dir", "--bin"], text=True).strip())
    command = bin_dir / ("freehand.exe" if os.name == "nt" else "freehand")
    if tool.is_symlink() or home.is_relative_to(tool.resolve()):
        raise ValueError("Unsafe tool directory. Keep FREEHAND_HOME outside the uv tool environment.")
    active = shutil.which("freehand")
    if active and (not command.exists() or not command.samefile(active)):
        raise ValueError(f"{active} is not the active uv tool. Switch to a uv tool installation first.")
    if (tool.exists() or command.exists()) and not (tool / "uv-receipt.toml").is_file():
        raise ValueError("Existing freehand is not managed by uv. Nothing was replaced.")
    check_config(home / "config.json")
    print(f"Installing FreeHand CLI. Keeping profile: {home}", flush=True)
    subprocess.run(["uv", "tool", "install", "--reinstall", "--python", "3.12", SOURCE], check=True)
    python = tool / ("Scripts/python.exe" if os.name == "nt" else "bin/python")
    subprocess.run([str(python), "-I", str(Path(__file__).resolve()), "--enable-cache"], check=True)
    print(f"Ready: {command}. Start a new session to use instruction caching.")
    if not shutil.which("freehand"):
        print("Run `uv tool update-shell` and reopen the terminal to use `freehand` on PATH.")


if __name__ == "__main__":
    try:
        if sys.argv[1:] == ["--enable-cache"]:
            os.umask(0o077)
            enable_cache()
        elif not sys.argv[1:]:
            install()
        else:
            raise SystemExit("Usage: uv run --isolated --no-project --python 3.12 scripts/install-fork.py")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"FreeHand installation stopped: {exc}") from None
