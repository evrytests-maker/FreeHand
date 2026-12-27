"""Git updates for the fork's uv CLI. Never run from a source checkout or update a pinned revision."""
from __future__ import annotations

import contextlib
import http.client
from importlib import metadata
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import tempfile
import threading
import time
from typing import Iterator
import urllib.request

import freehand
from freehand import session
from freehand.runtime import auth, osutil

REPO = "evrytests-maker/FreeHand"
REMOTE = f"https://github.com/{REPO}"
INTERVAL = 3600


def installed() -> str | None:
    """Use PEP 610 provenance; version numbers often stay the same between Git updates."""
    prefix = Path(sys.prefix)
    if not (prefix / "uv-receipt.toml").is_file() or prefix.name != "freehand-ai":
        return None
    if not Path(freehand.__file__).resolve().is_relative_to(prefix.resolve()):
        return None
    try:
        dist = metadata.distribution("freehand-ai")
        origin = json.loads(dist.read_text("direct_url.json") or "{}")
        vcs = origin["vcs_info"]
        if (origin["url"] not in (REMOTE, REMOTE + ".git") or vcs["vcs"] != "git"
                or vcs.get("requested_revision") != "main"):
            return None
        sha = vcs["commit_id"]
        return sha if isinstance(sha, str) and re.fullmatch("[0-9a-f]{40}", sha) else None
    except (OSError, ValueError, ImportError, KeyError, TypeError):
        return None


def _state() -> dict:
    try:
        data = json.loads((auth.home() / "fork-update.json").read_bytes())
    except (OSError, ValueError):
        return {}
    return data if isinstance(data, dict) else {}


def _fresh(state: dict, sha: str) -> bool:
    checked = state.get("checked")
    return (state.get("installed") == sha and isinstance(checked, (int, float))
            and 0 <= time.time() - checked < INTERVAL)


def _check(sha: str) -> None:
    try:
        with session._settings_lock():
            if _fresh(_state(), sha):
                return
            state = {"installed": sha, "checked": time.time()}
            session._atomic_write_json(auth.home() / "fork-update.json", state)
        # Do not silently downgrade, or replace a local revision after a history rewrite.
        url = f"https://api.github.com/repos/{REPO}/compare/{sha}...main?per_page=1"
        with urllib.request.urlopen(url, timeout=8) as response:
            comparison = json.load(response)
        if comparison.get("status") not in ("ahead", "diverged"):
            return
        with session._settings_lock():
            if _state() == state:
                state["status"] = comparison["status"]
                session._atomic_write_json(auth.home() / "fork-update.json", state)
    except (OSError, ValueError, AttributeError, TypeError, http.client.HTTPException):
        pass  # Checking for an update must not interrupt a session.


def check_later(sha: str) -> threading.Thread | None:
    if _fresh(_state(), sha):
        return None
    thread = threading.Thread(target=_check, args=(sha,), name="freehand-fork-check", daemon=True)
    thread.start()
    return thread


def _automatic() -> bool:
    cfg = session.load_settings()
    return (cfg.get("fork_auto_update") is True and cfg.get("update_check") is not False
            and not os.environ.get("FREEHAND_NO_UPDATE_CHECK"))


def notice(sha: str) -> str | None:
    state = _state()
    if state.get("installed") != sha or not state.get("status"):
        return None
    if state["status"] == "ahead" and _automatic():
        return "FreeHand fork update available. It will be applied after the last terminal session exits."
    return "FreeHand fork update available: freehand update"


def _upgrade(sha: str) -> None:
    if not _automatic() or installed() != sha:
        return
    if not _fresh(_state(), sha):
        _check(sha)  # Long-running terminal: the fork may have advanced since startup.
    state = _state()
    if state.get("installed") != sha or state.get("status") != "ahead":
        return
    uv = shutil.which("uv")
    if not uv or not Path(uv).is_absolute():
        return
    # Never read project-local uv configuration or upgrade a different tool directory.
    with tempfile.TemporaryDirectory() as cwd:
        tools = subprocess.check_output([uv, "--no-config", "tool", "dir"], cwd=cwd, text=True, timeout=10).strip()
        if not tools or (Path(tools) / "freehand-ai").resolve() != Path(sys.prefix).resolve():
            return
        print("Updating FreeHand from evrytests-maker/FreeHand@main…", file=sys.stderr)
        if sys.platform == "win32":
            # The running launcher is locked. Use the base interpreter, outside the tool being replaced.
            helper = Path(__file__).with_name("_win_tool_update.py")
            subprocess.Popen([sys._base_executable, "-I", str(helper), str(os.getpid()), uv, str(sys.prefix), sha],
                             cwd=tools, stdin=subprocess.DEVNULL)
        else:
            subprocess.run([uv, "--no-config", "tool", "upgrade", "freehand-ai"], cwd=cwd,
                           stdin=subprocess.DEVNULL, check=True, timeout=180)


@contextlib.contextmanager
def terminal() -> Iterator[None]:
    """The last clean terminal exit can upgrade. Keep the lock outside uv's replaceable environment."""
    sha = installed()
    if not sha or not osutil.can_lock():
        yield
        return
    try:
        lock = (Path(sys.prefix).parent / ".freehand-terminal.lock").open("a+b")
    except OSError:
        yield
        return
    with lock:
        try:
            osutil.lock(lock, exclusive=False)
        except OSError:
            yield
            return
        yield
        try:
            osutil.unlock(lock)
            osutil.lock(lock, blocking=False)
        except OSError:
            return  # Another terminal is still using the package.
        try:
            _upgrade(sha)
        except (OSError, subprocess.SubprocessError):
            print("FreeHand could not update automatically. Close all sessions and run: freehand update",
                  file=sys.stderr)
