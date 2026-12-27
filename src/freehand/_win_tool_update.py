"""One-shot Windows update helper, run by the base Python after a terminal session exits."""
from __future__ import annotations

import ctypes
from ctypes import wintypes
import json
from pathlib import Path
import subprocess
import sys
import tempfile
import time


def wait_for_exit(pid: int) -> bool:
    kernel = ctypes.WinDLL("kernel32", use_last_error=True)
    kernel.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
    kernel.OpenProcess.restype = wintypes.HANDLE
    kernel.WaitForSingleObject.argtypes = [wintypes.HANDLE, wintypes.DWORD]
    kernel.CloseHandle.argtypes = [wintypes.HANDLE]
    handle = kernel.OpenProcess(0x00100000, False, pid)  # SYNCHRONIZE only
    if not handle:
        return ctypes.get_last_error() == 87  # already gone
    try:
        return kernel.WaitForSingleObject(handle, 30000) == 0
    finally:
        kernel.CloseHandle(handle)


def upgrade(pid: int, uv: str, prefix: Path, sha: str) -> None:
    if not wait_for_exit(pid):
        return
    time.sleep(0.5)  # Let the launcher that waited for Python release freehand.exe too.
    # Use the same non-blocking lock as the CLI: a new terminal may have started while waiting.
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
    from freehand.runtime import osutil

    with (prefix.parent / ".freehand-terminal.lock").open("a+b") as lock:
        try:
            osutil.lock(lock, blocking=False)
        except BlockingIOError:
            return
        urls = list((prefix / "Lib" / "site-packages").glob("freehand_ai-*.dist-info/direct_url.json"))
        if len(urls) != 1 or json.loads(urls[0].read_bytes()).get("vcs_info", {}).get("commit_id") != sha:
            return
        with tempfile.TemporaryDirectory() as cwd:
            subprocess.run([uv, "--no-config", "tool", "upgrade", "freehand-ai"], cwd=cwd,
                           stdin=subprocess.DEVNULL, check=True, timeout=180)


if __name__ == "__main__":
    try:
        upgrade(int(sys.argv[1]), sys.argv[2], Path(sys.argv[3]), sys.argv[4])
    except (OSError, ValueError, subprocess.SubprocessError):
        raise SystemExit("FreeHand could not update automatically. Close all sessions and run: freehand update")
