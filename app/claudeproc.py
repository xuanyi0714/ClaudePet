"""Detect the Claude desktop app process and single-instance mutexes (ctypes only, no Qt)."""
from __future__ import annotations

import ctypes
from ctypes import wintypes

TH32CS_SNAPPROCESS = 0x2
PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
SYNCHRONIZE = 0x00100000

PET_MUTEX = "Local\\ClaudePet-running"
WATCHER_MUTEX = "Local\\ClaudePet-watcher"


class PROCESSENTRY32W(ctypes.Structure):
    _fields_ = [("dwSize", wintypes.DWORD), ("cntUsage", wintypes.DWORD), ("th32ProcessID", wintypes.DWORD),
                ("th32DefaultHeapID", ctypes.c_size_t), ("th32ModuleID", wintypes.DWORD),
                ("cntThreads", wintypes.DWORD), ("th32ParentProcessID", wintypes.DWORD),
                ("pcPriClassBase", ctypes.c_long), ("dwFlags", wintypes.DWORD), ("szExeFile", ctypes.c_wchar * 260)]


_k32 = ctypes.WinDLL("kernel32", use_last_error=True)
_k32.CreateToolhelp32Snapshot.restype = wintypes.HANDLE
_k32.OpenProcess.restype = wintypes.HANDLE
_k32.CreateMutexW.restype = wintypes.HANDLE
_k32.OpenMutexW.restype = wintypes.HANDLE
INVALID = wintypes.HANDLE(-1).value


def _image_path(pid: int) -> str:
    h = _k32.OpenProcess(PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
    if not h:
        return ""
    try:
        buf = ctypes.create_unicode_buffer(1024)
        size = wintypes.DWORD(1024)
        if _k32.QueryFullProcessImageNameW(h, 0, buf, ctypes.byref(size)):
            return buf.value
        return ""
    finally:
        _k32.CloseHandle(h)


def is_desktop_claude(path: str) -> bool:
    low = path.lower().replace("/", "\\")
    if not low.endswith("\\claude.exe"):
        return False
    # the desktop app (MSIX or Squirrel install); not the CLI or the app's bundled Claude Code copy
    return ("\\windowsapps\\claude_" in low or "\\anthropicclaude\\" in low) and "claude-code" not in low


def claude_desktop_running() -> bool:
    snap = _k32.CreateToolhelp32Snapshot(TH32CS_SNAPPROCESS, 0)
    if not snap or snap == INVALID:
        return False
    try:
        e = PROCESSENTRY32W()
        e.dwSize = ctypes.sizeof(PROCESSENTRY32W)
        ok = _k32.Process32FirstW(snap, ctypes.byref(e))
        while ok:
            if e.szExeFile.lower() == "claude.exe" and is_desktop_claude(_image_path(e.th32ProcessID)):
                return True
            ok = _k32.Process32NextW(snap, ctypes.byref(e))
        return False
    finally:
        _k32.CloseHandle(snap)


def wait_pid_exit(pid: int, timeout_ms: int = 10000) -> None:
    """Block until process `pid` has exited (or the timeout passes)."""
    h = _k32.OpenProcess(SYNCHRONIZE, False, pid)
    if not h:
        return
    try:
        _k32.WaitForSingleObject(h, timeout_ms)
    finally:
        _k32.CloseHandle(h)


def hold_mutex(name: str):
    """Create a named mutex; returns (handle, already_existed)."""
    h = _k32.CreateMutexW(None, False, name)
    existed = ctypes.get_last_error() == 183   # ERROR_ALREADY_EXISTS
    return h, existed


def mutex_exists(name: str) -> bool:
    h = _k32.OpenMutexW(SYNCHRONIZE, False, name)
    if h:
        _k32.CloseHandle(h)
        return True
    return False
