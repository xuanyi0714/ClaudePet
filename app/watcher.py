"""Tiny resident watcher: starts the pet when the Claude desktop app starts.

The pet quits by itself when Claude closes (see main.PetApp._follow_claude).
Runs with pythonw, no Qt; checks the process list every 3 seconds.
"""
from __future__ import annotations

import json
import os
import subprocess
import sys
import time

from .claudeproc import PET_MUTEX, WATCHER_MUTEX, claude_desktop_running, hold_mutex, mutex_exists
from .config import ROOT, SETTINGS_PATH

INTERVAL = 3.0


def follow_enabled() -> bool:
    try:
        return bool(json.loads(SETTINGS_PATH.read_text("utf-8")).get("follow_claude", True))
    except (OSError, ValueError):
        return True


def pythonw() -> str:
    venv = ROOT / ".venv" / "Scripts" / "pythonw.exe"
    if venv.exists():
        return str(venv)
    return sys.executable.replace("python.exe", "pythonw.exe")


def launch_pet() -> None:
    flags = 0x00000008 | 0x00000200          # DETACHED_PROCESS | CREATE_NEW_PROCESS_GROUP
    subprocess.Popen([pythonw(), str(ROOT / "ClaudePet.pyw")], cwd=str(ROOT), creationflags=flags,
                     close_fds=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)


def main() -> int:
    handle, existed = hold_mutex(WATCHER_MUTEX)
    if existed:
        return 0
    was_running = False
    last_launch = 0.0
    checks = 0
    while True:
        checks += 1
        if checks % 10 == 0 and not follow_enabled():
            return 0
        running = claude_desktop_running()
        if running and not was_running:
            # Claude just started (or was already running when the watcher came up)
            if not mutex_exists(PET_MUTEX) and time.monotonic() - last_launch > 15:
                last_launch = time.monotonic()
                try:
                    launch_pet()
                except OSError:
                    pass
        was_running = running
        time.sleep(INTERVAL)


if __name__ == "__main__":
    os.chdir(ROOT)
    sys.exit(main())
