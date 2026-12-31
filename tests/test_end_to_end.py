"""The real command on a real video file with Arabic names, as someone would run it."""

import json
import os
import shutil
import signal
import subprocess
import sys
import tempfile
import time
import unittest
import wave
from pathlib import Path

import numpy as np

from srt_fixing.tracks import EMBED_TITLE, list_tracks, read_srt, write_srt

from .synthetic import episode, retime, share_within

try:
    import webrtcvad
except ImportError:
    webrtcvad = None

RATE = 16000
WINDOWS = os.name == "nt"
# Presses Ctrl+C in a console of its own, so the test itself does not hear it
PRESS = """
import ctypes, os, signal, subprocess, sys, time
from pathlib import Path
ctypes.windll.kernel32.SetConsoleCtrlHandler(None, False)
with open(sys.argv[1], "wb") as out:
    child = subprocess.Popen(sys.argv[3:], stdout=out, stderr=out)
    while not Path(sys.argv[2]).exists():
        if child.poll() is not None:
            sys.exit(99)
        time.sleep(0.1)
    signal.signal(signal.SIGINT, signal.SIG_IGN)
    os.kill(0, signal.CTRL_C_EVENT)
    sys.exit(child.wait(60))
"""


def voice(blocks, path):
    """A buzz shaped like vowels while a line is spoken; webrtcvad takes it for speech."""
    length = int((blocks[-1].end + 5) * RATE)
    t = np.arange(length) / RATE
    phase = 2 * np.pi * np.cumsum(120 + 15 * np.sin(2 * np.pi * 0.7 * t)) / RATE
    sound = np.zeros(length)
    for k in range(1, 28):
        pitch = 120 * k
        loud = sum(np.exp(-((pitch - formant) / 180) ** 2) for formant in (500, 1500, 2500)) + 0.02
        sound += loud * np.sin(k * phase)
    spoken = np.zeros(length)
    for b in blocks:
        spoken[int(b.start * RATE):int(b.end * RATE)] = 1
    sound *= spoken * (0.6 + 0.4 * np.sin(2 * np.pi * 4 * t))
    sound += np.random.default_rng(1).normal(0, 0.002, length)
    with wave.open(str(path), "wb") as file:
        file.setnchannels(1)
        file.setsampwidth(2)
        file.setframerate(RATE)
        file.writeframes((sound / np.abs(sound).max() * 20000).astype("<i2").tobytes())


@unittest.skipUnless(shutil.which("ffmpeg") and webrtcvad, "needs ffmpeg and webrtcvad")
class EndToEnd(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        made = Path(folder.name)
        english, cls.truth = episode(5, count=150)
        voice(english, made / "a.wav")
        write_srt(made / "en.srt", english)
        write_srt(made / "ar.srt", retime(cls.truth, lambda t: (t + 12) / 0.96))
        cls.model = made / "model.mkv"
        subprocess.run(["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"testsrc=size=64x64:rate=2:duration={english[-1].end + 5}",
                        "-i", str(made / "a.wav"), "-i", str(made / "en.srt"), "-i", str(made / "ar.srt"), "-map", "0", "-map", "1", "-map", "2",
                        "-map", "3", "-c:v", "mpeg4", "-c:a", "aac", "-c:s", "srt", "-metadata:s:a:0", "language=eng", "-metadata:s:s:0", "language=eng",
                        "-metadata:s:s:1", "language=ara", "-metadata:s:s:1", "title=ترجمة عربية", str(cls.model)], check=True)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.temp = Path(folder.name) / "أفلامي", Path(folder.name) / "temp"
        self.season = self.root / "مسلسل تجربة" / "الموسم 1"
        self.season.mkdir(parents=True)
        self.temp.mkdir()
        self.env = {**os.environ, "TMPDIR": str(self.temp), "TEMP": str(self.temp), "TMP": str(self.temp),
                    "PYTHONPATH": os.pathsep.join(sys.path)}

    def run_command(self, *words):
        done = subprocess.run([sys.executable, "-m", "srt_fixing", *map(str, words)], capture_output=True, env=self.env, timeout=300)
        return done.returncode, (done.stdout + done.stderr).decode("utf-8", "replace")

    def test_check_then_embed(self):
        video = self.season / "حلقة 1.mkv"
        shutil.copy(self.model, video)
        code, out = self.run_command(self.root)
        self.assertEqual(code, 0, out)
        self.assertIn("Fixed 1", out)
        fixed = read_srt(self.season / "حلقة 1.fixed.ar.srt")
        self.assertEqual([b.text for b in fixed], [b.text for b in self.truth])
        self.assertGreater(share_within(fixed, self.truth), 0.9)
        self.assertNotIn(b"\r", (self.season / "حلقة 1.fixed.ar.srt").read_bytes())  # the same file on every system
        state = json.loads((self.root / ".srt-fixing" / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(list(state), ["مسلسل تجربة/الموسم 1/حلقة 1.mkv"])
        report, = (self.root / ".srt-fixing" / "runs").glob("*.html")
        self.assertIn("حلقة 1", report.read_text(encoding="utf-8"))

        self.assertIn("Unchanged since the last check: 1", self.run_command(self.root)[1])
        code, out = self.run_command("embed", self.root, "--only", os.path.join("مسلسل تجربة", "الموسم 1"), "--yes")
        self.assertEqual((code, "Embedded into 1 video" in out), (0, True), out)
        self.assertEqual([p.name for p in self.season.iterdir()], ["حلقة 1.mkv"])
        self.assertEqual([t.title for t in list_tracks(video)][-2:], ["ترجمة عربية", EMBED_TITLE])
        self.assertIn("Unchanged since the last check: 1", self.run_command(self.root)[1])
        self.assertEqual(list(self.temp.iterdir()), [])

    def test_ctrl_c_leaves_nothing_behind(self):
        for i in range(12):
            shutil.copy(self.model, self.season / f"حلقة {i}.mkv")
        command = [sys.executable, "-m", "srt_fixing", str(self.root)]
        first, log = self.root / ".srt-fixing" / "state.json", self.temp.with_name("log")  # written after the first video
        if WINDOWS:
            code = subprocess.run([sys.executable, "-c", PRESS, str(log), str(first), *command], env=self.env, timeout=200,
                                  creationflags=subprocess.CREATE_NEW_CONSOLE).returncode
        else:
            with log.open("wb") as out:
                child = subprocess.Popen(command, stdout=out, stderr=out, env=self.env, start_new_session=True)
                while not first.exists() and child.poll() is None:
                    time.sleep(0.05)
                os.killpg(child.pid, signal.SIGINT)
                code = child.wait(60)
        text = log.read_text(encoding="utf-8", errors="replace")
        self.assertEqual(code, 130, text)
        self.assertIn("Stopped early", text)
        self.assertNotIn("Traceback", text)
        self.assertRegex(text, r"Errors 0")
        self.assertEqual(list(self.temp.iterdir()), [])
        self.assertLess(len(json.loads(first.read_text(encoding="utf-8"))), 12)
        code, out = self.run_command(self.root, "--dry-run")  # the rest is still to be done
        self.assertRegex(out, r"Unchanged since the last check: \d")


if __name__ == "__main__":
    unittest.main()
