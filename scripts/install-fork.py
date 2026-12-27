"""Install the fork with uv and enable instruction caching for new and existing compatible sessions."""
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


def eligible(settings: dict) -> bool:
    from freehand.runtime.providers import Responses, deployment

    return ("cache_instructions" not in settings
            and settings.get("provider", Responses.name) == Responses.name
            and settings.get("auth", "auto") in ("auto", "chatgpt", "api_key")
            and not settings.get("gateway") and settings.get("reasoning_effort") != "persistent"
            and str(settings.get("api_base", Responses.api_base)).rstrip("/") == Responses.api_base
            and deployment(settings.get("model"), settings.get("accounts")) in Responses.CACHE_INSTRUCTION_MODELS)


def enable_existing_sessions() -> None:
    from freehand import session
    from freehand.runtime import osutil

    root = session.sessions_dir()
    if osutil.is_link(root) or not root.is_dir():
        return
    backups = None
    updated = skipped = 0
    for folder in root.iterdir():
        path = folder / "config.json"
        try:
            if (osutil.is_link(folder) or not folder.is_dir() or (folder / session.TRASHED_AT).exists()
                    or osutil.is_link(path) or not path.is_file() or path.stat().st_nlink != 1):
                continue
            raw = path.read_bytes()
            settings = json.loads(raw)
            if not isinstance(settings, dict):
                raise ValueError("Invalid session settings")
            if not eligible(settings):
                continue
            with session.locked(folder):
                # A session may have been edited between discovery and acquiring its lock.
                if osutil.is_link(path) or path.read_bytes() != raw:
                    raise RuntimeError("Settings changed")
                if backups is None:
                    backups = Path(tempfile.mkdtemp(dir=root.parent, prefix="session-configs-"))
                    print(f"Session settings backups: {backups}")
                target = backups / folder.name
                target.mkdir(mode=0o700)
                with (target / "config.json").open("xb") as backup:
                    backup.write(raw)
                    backup.flush()
                    os.fsync(backup.fileno())
                settings["cache_instructions"] = True
                session._atomic_write_json(path, settings)
                updated += 1
        except (OSError, RuntimeError, ValueError):
            skipped += 1
            print(f"Skipped busy or unreadable session: {folder.name}", file=sys.stderr)
    print(f"Existing sessions updated: {updated}. Busy or unreadable: {skipped}.")


def enable_cache(auto_update: bool = False) -> None:
    # Use the installed package's lock and atomic writer, without re-syncing unrelated connection settings.
    from freehand import session

    if "cache_instructions" not in session.USER_SETTINGS:
        raise ValueError("The installed FreeHand does not support cache_instructions. Settings left untouched.")
    with session._settings_lock():
        path = session.settings_path()
        check_config(path)
        settings = session.read_settings()
        if (settings.get("cache_instructions") is not True
                or (auto_update and settings.get("fork_auto_update") is not True)):
            if path.exists():
                with tempfile.NamedTemporaryFile(dir=path.parent, prefix="config.before-fork-", suffix=".bak",
                                                 delete=False) as backup:
                    backup.write(path.read_bytes())
                    backup.flush()
                    os.fsync(backup.fileno())
                print(f"Settings backup: {backup.name}")
            settings["cache_instructions"] = True
            if auto_update:
                settings["fork_auto_update"] = True
            session.write_settings(settings)
    # A previous installer may already have set the global default without updating older chats.
    enable_existing_sessions()


def install(auto_update: bool = False) -> None:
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
    flags = ["--auto-update"] if auto_update else []
    subprocess.run([str(python), "-I", str(Path(__file__).resolve()), "--enable-cache", *flags], check=True)
    print(f"Ready: {command}. Reopen FreeHand to load the updated session settings.")
    if not shutil.which("freehand"):
        print("Run `uv tool update-shell` and reopen the terminal to use `freehand` on PATH.")


if __name__ == "__main__":
    try:
        if sys.argv[1:] in (["--enable-cache"], ["--enable-cache", "--auto-update"]):
            os.umask(0o077)
            enable_cache(auto_update="--auto-update" in sys.argv)
        elif sys.argv[1:] in ([], ["--auto-update"]):
            install(auto_update="--auto-update" in sys.argv)
        else:
            raise SystemExit("Usage: uv run --isolated --no-project --python 3.12 scripts/install-fork.py "
                             "[--auto-update]")
    except (OSError, ValueError, subprocess.CalledProcessError) as exc:
        raise SystemExit(f"FreeHand installation stopped: {exc}") from None
