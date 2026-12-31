"""What Windows does differently from macOS and Linux. Nothing else in the package asks which system it is on."""

import contextlib
import io
import multiprocessing
import os
import shlex
import shutil
import signal
import subprocess
import sys
import tempfile
from concurrent.futures import Executor
from pathlib import Path

WINDOWS = os.name == "nt"
NICENESS = 10
UTF8 = {"text": True, "encoding": "utf-8", "errors": "replace"}  # what ffmpeg writes, whatever the system's own encoding is
WINGET = {"ffmpeg": "Gyan.FFmpeg", "tesseract": "UB-Mannheim.TesseractOCR"}
_STOP_SECONDS = 10

# Ctrl+C, and closing the terminal; each system has only some of them
STOP_SIGNALS = [getattr(signal, name) for name in ("SIGINT", "SIGTERM", "SIGHUP", "SIGBREAK") if hasattr(signal, name)]


# ── Programs ──────────────────────────────────────────────────────────────────
def find_tesseract() -> str | None:
    """Its Windows installer does not add it to the PATH."""
    found = shutil.which("tesseract")
    usual = Path(os.environ.get("ProgramFiles", "")) / "Tesseract-OCR" / "tesseract.exe"
    return found or (str(usual) if WINDOWS and usual.is_file() else None)


def install_commands(names: list[str]) -> list[list[str]]:
    """How to install ffmpeg or tesseract here; empty where the user has to do it."""
    if WINDOWS and shutil.which("winget"):
        return [["winget", "install", "--exact", "--id", WINGET[name]] for name in names]
    if sys.platform == "darwin" and shutil.which("brew"):
        return [["brew", "install", *names]]
    return []


def manual_install(names: list[str]) -> str:
    commands = install_commands(names)
    if commands:
        return "\n".join(["Install it with:", *(f"  {' '.join(command)}" for command in commands)])
    if WINDOWS:
        pages = {"ffmpeg": "https://ffmpeg.org/download.html", "tesseract": "https://github.com/UB-Mannheim/tesseract/wiki"}
        return "\n".join(f"Install {name} from {pages[name]}" + " and add it to the PATH." * (name == "ffmpeg") for name in names)
    if sys.platform == "darwin":
        return f"Install Homebrew from https://brew.sh, then run:\n  brew install {' '.join(names)}"
    packages = " ".join({"tesseract": "tesseract-ocr"}.get(name, name) for name in names)
    return f"Install it with your package manager, for example:\n  sudo apt install {packages}"


def install(command: list[str]) -> None:
    """In plain sight: the installer shows its progress and asks its own questions."""
    subprocess.run(command)


def refresh_path() -> None:
    """A Windows terminal that was open before an installation does not know the new programs yet."""
    if not WINDOWS:
        return
    import winreg
    known = os.environ.get("PATH", "").split(os.pathsep)
    for root, key in ((winreg.HKEY_LOCAL_MACHINE, r"SYSTEM\CurrentControlSet\Control\Session Manager\Environment"),
                      (winreg.HKEY_CURRENT_USER, "Environment")):
        with contextlib.suppress(OSError), winreg.OpenKey(root, key) as opened:
            added = os.path.expandvars(winreg.QueryValueEx(opened, "Path")[0]).split(os.pathsep)
            known += [folder for folder in added if folder and folder not in known]
    os.environ["PATH"] = os.pathsep.join(known)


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
        os.setpgrp()  # it leads a group of its own, with everything it starts


def end_at_once(pool: Executor) -> None:
    """End every worker, together with the programs it started, whatever they are doing. Nothing is lost:
    results are saved by the main process, which also removes the temporary files."""
    workers = multiprocessing.active_children()
    if WINDOWS:
        # Python prints an error of its own when a job was just being handed over, which would only alarm the user
        with contextlib.redirect_stderr(io.StringIO()):
            for worker in workers:
                subprocess.run(["taskkill", "/F", "/T", "/PID", str(worker.pid)], capture_output=True)
            pool.shutdown(wait=True, cancel_futures=True)
    else:
        for worker in workers:
            try:
                os.killpg(worker.pid, signal.SIGKILL)
            except ProcessLookupError:  # it has not started its group yet, or is gone
                worker.kill()
        pool.shutdown(wait=False, cancel_futures=True)
    for worker in workers:
        worker.join(_STOP_SECONDS)
