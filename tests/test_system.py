import os
import subprocess
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

from srt_fixing import library, system

PRIORITY = """
import ctypes
kernel = ctypes.WinDLL("kernel32")
kernel.GetCurrentProcess.restype = ctypes.c_void_p
kernel.GetPriorityClass.argtypes = [ctypes.c_void_p]
print(kernel.GetPriorityClass(kernel.GetCurrentProcess()))
"""
HAND_OVER = """
import sys, time
from srt_fixing.library import _new_pool
from srt_fixing.system import end_at_once
if __name__ == "__main__":
    for i in range(8):
        pool = _new_pool(sys.argv[1])
        pool.submit(time.sleep, 0).result()
        for _ in range(3):
            pool.submit(time.sleep, 60)
        time.sleep(i / 500)
        end_at_once(pool)
        print("stopped")
"""
OWN = PRIORITY if system.WINDOWS else "import os; print(os.getpriority(os.PRIO_PROCESS, 0))"


def child_priority() -> int:
    return int(subprocess.run([sys.executable, "-c", OWN], capture_output=True, check=True).stdout)


def is_low(priority: int) -> bool:
    if system.WINDOWS:
        return priority == subprocess.BELOW_NORMAL_PRIORITY_CLASS
    return priority >= min(os.getpriority(os.PRIO_PROCESS, 0) + system.NICENESS, 19)


def start_child_and_wait(marker: str) -> None:
    """A worker busy with a program of its own."""
    subprocess.run([sys.executable, "-c", f"import time\nopen({marker!r}, 'w').close()\n"
                    f"while True:\n    time.sleep(0.05)\n    open({marker!r}, 'a').write('x')"])


class Workers(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory(ignore_cleanup_errors=True)
        self.addCleanup(folder.cleanup)
        self.temp = Path(folder.name)
        self.pool = library._new_pool(folder.name)

    def test_temporary_files_and_priority(self):
        self.addCleanup(self.pool.shutdown)
        self.assertEqual(self.pool.submit(tempfile.gettempdir).result(60), str(self.temp))
        self.assertTrue(is_low(self.pool.submit(child_priority).result(60)))

    def test_stopping_also_ends_the_programs_they_started(self):
        marker = self.temp / "alive"
        self.pool.submit(start_child_and_wait, str(marker))
        limit = time.monotonic() + 60
        while not (marker.exists() and marker.stat().st_size) and time.monotonic() < limit:
            time.sleep(0.05)
        system.end_at_once(self.pool)
        size = marker.stat().st_size
        time.sleep(0.5)
        self.assertEqual(marker.stat().st_size, size)


    def test_stopping_while_jobs_are_handed_over_prints_nothing(self):
        self.pool.shutdown()
        done = subprocess.run([sys.executable, "-c", HAND_OVER, str(self.temp)], capture_output=True, timeout=120,
                              env={**os.environ, "PYTHONPATH": os.pathsep.join(sys.path)})
        self.assertEqual((done.returncode, done.stdout.split(), done.stderr), (0, [b"stopped"] * 8, b""))


class Programs(unittest.TestCase):
    def test_started_quietly(self):
        process = system.start_quietly([sys.executable, "-c", OWN], stdout=subprocess.PIPE)
        self.assertTrue(is_low(int(process.communicate(timeout=60)[0])))

    def test_paths_are_quoted_for_the_terminal(self):
        with patch.object(system, "WINDOWS", True):
            self.assertEqual(system.quoted("C:\\My Films"), '"C:\\My Films"')
        with patch.object(system, "WINDOWS", False):
            self.assertEqual(system.quoted("/My Films"), "'/My Films'")

    def test_tesseract_is_found_where_its_windows_installer_puts_it(self):
        with tempfile.TemporaryDirectory() as folder, patch.object(system.shutil, "which", return_value=None), \
                patch.dict(os.environ, {"ProgramFiles": folder}):
            usual = Path(folder) / "Tesseract-OCR" / "tesseract.exe"
            with patch.object(system, "WINDOWS", True):
                self.assertIsNone(system.find_tesseract())
                usual.parent.mkdir()
                usual.touch()
                self.assertEqual(system.find_tesseract(), str(usual))
            with patch.object(system, "WINDOWS", False):
                self.assertIsNone(system.find_tesseract())

    def test_install_commands_use_the_installer_of_the_system(self):
        both = ["ffmpeg", "tesseract"]
        for windows, platform, installer, wanted in (
                (False, "darwin", "brew", [["brew", "install", "ffmpeg", "tesseract"]]),
                (True, "win32", "winget", [["winget", "install", "--exact", "--id", "Gyan.FFmpeg"],
                                           ["winget", "install", "--exact", "--id", "UB-Mannheim.TesseractOCR"]]),
                (False, "linux", "apt", [])):
            with patch.object(system, "WINDOWS", windows), patch.object(system.sys, "platform", platform), \
                    patch.object(system.shutil, "which", side_effect=lambda name: name if name == installer else None):
                self.assertEqual(system.install_commands(both), wanted, platform)
                self.assertIn("ffmpeg", system.manual_install(both).lower())
            with patch.object(system, "WINDOWS", windows), patch.object(system.sys, "platform", platform), \
                    patch.object(system.shutil, "which", return_value=None):
                self.assertEqual(system.install_commands(both), [])
                self.assertIn("tesseract", system.manual_install(["tesseract"]))
                self.assertNotIn("ffmpeg", system.manual_install(["tesseract"]))

    def test_refreshing_the_path_only_adds_to_it(self):
        with patch.dict(os.environ, {"PATH": "first"}):
            system.refresh_path()
            parts = os.environ["PATH"].split(os.pathsep)
            self.assertEqual(parts[0], "first")
            self.assertEqual(any("system32" in p.lower() for p in parts), system.WINDOWS)
            system.refresh_path()
            self.assertEqual(os.environ["PATH"].split(os.pathsep), parts)


if __name__ == "__main__":
    unittest.main()
