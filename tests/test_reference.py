import random
import shutil
import subprocess
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

from srt_fixing.reference import FRAMES, check_audio, detect_speech
from srt_fixing.tracks import pick_audio

from .synthetic import episode, retime


def speech_for(blocks, seed=0):
    """Speech roughly under each block, plus talk nobody subtitled and small gaps."""
    rnd = random.Random(seed)
    speech = np.zeros(int((blocks[-1].end + 60) * FRAMES), dtype=bool)
    for b in blocks:
        if rnd.random() < 0.9:
            speech[int((b.start + rnd.uniform(-0.1, 0.2)) * FRAMES):int((b.end - rnd.uniform(0, 0.8)) * FRAMES)] = True
    for _ in range(120):
        at = rnd.randrange(len(speech))
        speech[at:at + rnd.randrange(20, 200)] = rnd.random() < 0.6
    return speech


class CheckAudio(unittest.TestCase):
    def setUp(self):
        self.blocks = episode(60)[0]
        self.speech = speech_for(self.blocks)

    def test_finds_the_offset_to_add(self):
        for moved in (0, 12, -3.4, 45):
            check = check_audio(self.speech, retime(self.blocks, lambda t: t - moved))
            self.assertAlmostEqual(check.offset, moved, delta=0.3)
            self.assertTrue(check.clear and check.steady, moved)

    def test_other_episode_is_not_clear(self):
        for seed in range(61, 66):
            self.assertFalse(check_audio(self.speech, episode(seed)[0]).clear, seed)

    def test_drifting_track_is_not_steady(self):
        check = check_audio(self.speech, retime(self.blocks, lambda t: t * 1.002))
        self.assertFalse(check.clear and check.steady)

    def test_silence_and_empty_are_not_clear(self):
        self.assertFalse(check_audio(np.zeros(100_000, dtype=bool), self.blocks).clear)
        self.assertFalse(check_audio(self.speech, []).clear)
        self.assertFalse(check_audio(np.zeros(0, dtype=bool), self.blocks).clear)


class LoudIsSpeech:
    """Stands in for webrtcvad, which the plain test environment lacks."""
    def __init__(self, _):
        pass

    def is_speech(self, frame, _):
        return int(np.abs(np.frombuffer(frame, dtype=np.int16)).max()) > 500


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class RealFile(unittest.TestCase):
    """A dubbed track first, beginning 6 s into the file, then a commentary, then the English one."""
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.video = Path(folder.name) / "v.mkv"
        tone = ["-f", "lavfi", "-i", "sine=frequency=300:duration=4"]
        subprocess.run(["ffmpeg", "-v", "error", "-itsoffset", "6", *tone, *tone, *tone, "-map", "0", "-map", "1", "-map", "2",
                        "-c:a", "ac3", "-metadata:s:a:0", "language=ita", "-metadata:s:a:1", "language=eng",
                        "-metadata:s:a:1", "title=Commentary", "-metadata:s:a:2", "language=eng", str(self.video)], check=True)
        patcher = patch.dict("sys.modules", webrtcvad=type("M", (), {"Vad": LoudIsSpeech}))
        patcher.start()
        self.addCleanup(patcher.stop)

    def test_late_track_keeps_its_place(self):
        for track, begin in ((0, 6), (2, 0)):
            heard = np.flatnonzero(detect_speech(self.video, track))
            self.assertAlmostEqual(heard[0] / FRAMES, begin, delta=0.1)

    def test_english_speech_is_listened_to(self):
        self.assertEqual(pick_audio(self.video), 2)


if __name__ == "__main__":
    unittest.main()
