from __future__ import annotations

import ctypes
import os
import sys
import threading
import time
from pathlib import Path
from typing import Optional

DEFAULT_STANDALONE_PORT = 8017

_PROCESS_QUERY_LIMITED_INFORMATION = 0x1000
_ERROR_ACCESS_DENIED = 5
_STILL_ACTIVE = 259


def is_pid_alive(pid: int) -> bool:
    """Return True if a process with the given OS PID is currently running."""
    if not isinstance(pid, int) or isinstance(pid, bool) or pid <= 0:
        return False

    if sys.platform == "win32":
        from ctypes import wintypes

        kernel32 = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel32.OpenProcess.argtypes = [wintypes.DWORD, wintypes.BOOL, wintypes.DWORD]
        kernel32.OpenProcess.restype = wintypes.HANDLE
        kernel32.GetExitCodeProcess.argtypes = [wintypes.HANDLE, ctypes.POINTER(wintypes.DWORD)]
        kernel32.GetExitCodeProcess.restype = wintypes.BOOL
        kernel32.CloseHandle.argtypes = [wintypes.HANDLE]
        kernel32.CloseHandle.restype = wintypes.BOOL

        handle = kernel32.OpenProcess(_PROCESS_QUERY_LIMITED_INFORMATION, False, pid)
        if not handle:
            return ctypes.get_last_error() == _ERROR_ACCESS_DENIED
        try:
            exit_code = wintypes.DWORD()
            if not kernel32.GetExitCodeProcess(handle, ctypes.byref(exit_code)):
                return False
            return exit_code.value == _STILL_ACTIVE
        finally:
            kernel32.CloseHandle(handle)

    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


def resource_dir(anchor_file: str | Path) -> Path:
    """Return PyInstaller's _MEIPASS directory when frozen, or anchor_file's parent."""
    if getattr(sys, "frozen", False) and hasattr(sys, "_MEIPASS"):
        return Path(sys._MEIPASS)
    return Path(anchor_file).resolve().parent


def prepend_bundled_bin_to_path() -> Optional[Path]:
    """Prepend the frozen executable's directory to PATH so bundled binaries resolve first."""
    if not getattr(sys, "frozen", False):
        return None
    bin_dir = Path(sys.executable).resolve().parent
    bin_str = str(bin_dir)
    current_path = os.environ.get("PATH", "")
    parts = [p for p in current_path.split(os.pathsep) if p] if current_path else []
    if not parts or parts[0] != bin_str:
        os.environ["PATH"] = os.pathsep.join([bin_str, *parts]) if parts else bin_str
    return bin_dir


def exit_if_parent_gone(parent_pid: Optional[int]) -> None:
    """Exit immediately if parent_pid is no longer running, ignoring broken stderr pipes."""
    if parent_pid is None or is_pid_alive(parent_pid):
        return
    try:
        print(
            f"[sidecar] Parent PID {parent_pid} is gone, shutting down.",
            file=sys.stderr,
            flush=True,
        )
    except OSError:
        pass
    os._exit(0)


def start_parent_watchdog(
    parent_pid: Optional[int], interval_s: float = 1.0
) -> Optional[threading.Thread]:
    """Monitor parent_pid in a daemon thread independent of the ASGI event loop."""
    if parent_pid is None:
        return None

    def _watch() -> None:
        while True:
            exit_if_parent_gone(parent_pid)
            time.sleep(interval_s)

    thread = threading.Thread(target=_watch, name="parent-watchdog", daemon=True)
    thread.start()
    return thread
