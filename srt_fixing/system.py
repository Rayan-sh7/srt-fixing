"""What Windows does differently from macOS and Linux. Nothing else in the package asks which system it is on."""

import contextlib
import multiprocessing
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from pathlib import Path

WINDOWS = os.name == "nt"
NICENESS = 10
UTF8 = {"text": True, "encoding": "utf-8", "errors": "replace"}  # what ffmpeg writes, whatever the system's own encoding is
_STOP_SECONDS = 10

# Ctrl+C, and closing the terminal; each system has only some of them
STOP_SIGNALS = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK") if hasattr(signal, name)]


# ── Programs ──────────────────────────────────────────────────────────────────
def find_tesseract() -> str | None:
    """Its Windows installer does not add it to the PATH."""
    found = shutil.which("tesseract")
    usual = Path(os.environ.get("ProgramFiles", "")) / "Tesseract-OCR" / "tesseract.exe"
    return found or (str(usual) if WINDOWS and usual.is_file() else None)


def start_quietly(command: list[str], **options) -> subprocess.Popen:
    """At low priority, and deaf to Ctrl+C: the caller decides when to stop it."""
    if WINDOWS:
        flags = subprocess.BELOW_NORMAL_PRIORITY_CLASS | subprocess.CREATE_NEW_PROCESS_GROUP
        return subprocess.Popen(command, creationflags=flags, **options)
    return subprocess.Popen(["nice", "-n", str(NICENESS), *command], process_group=0, **options)


def quoted(path: Path) -> str:
    """A path as it must be typed in the terminal."""
    return subprocess.list2cmdline([str(path)]) if WINDOWS else shlex.quote(str(path))


# ── Worker processes ──────────────────────────────────────────────────────────
def start_worker(temp: str) -> None:
    """Runs first in every worker. The programs it starts inherit the low priority, so playing a film stays
    smooth, and do not hear Ctrl+C: only the main process does, which then stops the run in order."""
    tempfile.tempdir = temp  # removed by the main process, even if this one is cut off
    if WINDOWS:
        import ctypes
        kernel = ctypes.WinDLL("kernel32", use_last_error=True)
        kernel.GetCurrentProcess.restype = ctypes.c_void_p
        kernel.SetPriorityClass.argtypes = [ctypes.c_void_p, ctypes.c_uint32]
        kernel.SetPriorityClass(kernel.GetCurrentProcess(), subprocess.BELOW_NORMAL_PRIORITY_CLASS)
        kernel.SetConsoleCtrlHandler(None, True)
    else:
        with contextlib.suppress(PermissionError):  # it is at the lowest priority already
            os.nice(NICENESS)
        os.setpgrp()
        signal.signal(signal.SIGTERM, lambda *_: sys.exit())


def stop_workers() -> list[multiprocessing.Process]:
    """Ask every worker to end, together with the programs it started. `wait_for` them afterwards."""
    workers = multiprocessing.active_children()
    for worker in workers:
        if WINDOWS:  # ending a process there leaves its children running, so the whole tree is ended
            subprocess.run(["taskkill", "/F", "/T", "/PID", str(worker.pid)], capture_output=True)
        else:
            worker.terminate()
    return workers


def wait_for(workers: list[multiprocessing.Process]) -> None:
    for worker in workers:
        worker.join(_STOP_SECONDS)
