import json
import os
import shutil
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from srt_fixing import embed
from srt_fixing.embed import CannotEmbed, Stopped, embed_library, embed_video, embeddable
from srt_fixing.library import load_state, output_of, same_times, save_state, signature_of
from srt_fixing.models import Block
from srt_fixing.tracks import EMBED_TITLE, arabic_tracks, extract_tracks, list_tracks, read_srt, write_srt

OLD = [Block(1, 2, "قديم"), Block(3, 4, "ثاني")]
NEW = [Block(1.5, 2.5, "\u202bسطر أول\u202c\nوثاني"), Block(3.2, 4.1, '<font color="#ff0000">لون</font>')]
LATE = Block(30, 32, "بعد النهاية")


@unittest.skipUnless(shutil.which("ffmpeg"), "needs ffmpeg")
class Embedding(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        folder = tempfile.TemporaryDirectory()
        cls.addClassCleanup(folder.cleanup)
        cls.models = Path(folder.name)
        write_srt(cls.models / "old.srt", OLD)
        for suffix, codec in ((".mkv", "srt"), (".mp4", "mov_text")):
            subprocess.run(
                ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc=size=64x64:rate=10:duration=8", "-itsoffset", "1.5",
                 "-f", "lavfi", "-i", "sine=duration=5", "-i", str(cls.models / "old.srt"), "-map", "0", "-map", "1", "-map", "2",
                 "-map", "2", "-c:v", "mpeg4", "-c:a", "aac", "-c:s", codec, "-metadata:s:s:0", "language=ara",
                 "-metadata:s:s:1", "language=eng", "-disposition:s:0", "default", "-disposition:s:1", "forced",
                 str(cls.models / f"model{suffix}")], check=True)

    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.state = Path(folder.name) / "media", Path(folder.name) / "state"
        (self.root / "Show").mkdir(parents=True)

    def video(self, name="A.mkv", blocks=(*NEW, LATE)):
        video = self.root / "Show" / name
        shutil.copy(self.models / f"model{video.suffix}", video)
        write_srt(output_of(video), list(blocks))
        state = load_state(self.state)
        state[f"Show/{name}"] = {"signature": signature_of(video), "open": ""}
        save_state(self.state, state)
        return video

    def subtitles(self, video):
        return [s for s in embed._probe(video)["streams"] if s["codec_type"] == "subtitle"]

    @staticmethod
    def refuse_the_video(source, target, real=os.replace):
        """Windows does not let go of a video that a player has open."""
        if Path(target).suffix == ".mkv":
            raise PermissionError("in use")
        real(source, target)

    def assert_untouched(self, video, before):
        self.assertEqual(video.read_bytes(), before)
        self.assertTrue(output_of(video).exists())
        self.assertEqual(sorted(p.name for p in video.parent.iterdir()), sorted([video.name, output_of(video).name]))

    def test_new_track_is_default_and_the_old_ones_stay(self):
        for name in ("A.mkv", "B.mp4"):
            video = self.video(name)
            embed_video(video, output_of(video))
            tracks = self.subtitles(video)
            self.assertEqual([s["disposition"]["default"] for s in tracks], [0, 0, 1], name)
            self.assertEqual([s["disposition"]["forced"] for s in tracks], [0, 1, 0], name)
            self.assertEqual(list(video.parent.glob(f"{video.stem}*")), [video])  # the loose file is inside now
            ours = next(t for t in list_tracks(video) if t.title == EMBED_TITLE)
            self.assertEqual((ours.language, arabic_tracks(list_tracks(video))[0].index != ours.index), ("ara", True))
            with tempfile.TemporaryDirectory() as folder:
                inside = read_srt(extract_tracks(video, [ours], Path(folder))[ours.index])
            self.assertTrue(same_times(inside, NEW), name)

    def test_embedding_again_replaces_our_track(self):
        video = self.video()
        embed_video(video, output_of(video))
        write_srt(output_of(video), [Block(5, 6, "جديد")])
        embed_video(video, output_of(video))
        self.assertEqual(len(self.subtitles(video)), 3)

    def moved(self, seconds):
        """The copy as some versions of ffmpeg write it: everything starts a little later, together."""
        def fake(path, probe=embed._probe):
            facts = probe(path)
            if embed.WORKING in path.name:
                for stream in facts["streams"]:
                    stream["start_time"] = str(float(stream.get("start_time", 0)) + seconds)
            return facts
        return patch.object(embed, "_probe", fake)

    def test_all_tracks_may_move_together_a_little(self):
        video = self.video()
        with self.moved(0.064):
            embed_video(video, output_of(video))
        self.assertEqual(len(self.subtitles(video)), 3)

    def test_any_doubt_leaves_the_video_alone(self):
        video = self.video()
        before = video.read_bytes()
        probe = embed._probe

        def altered(change):
            def fake(path):
                facts = probe(path)
                if embed.WORKING in path.name:
                    change(facts)
                return facts
            return patch.object(embed, "_probe", fake)

        doubts = {
            "content": patch.object(embed, "_fingerprints", side_effect=[["v,MD5=1"], ["v,MD5=2"]]),
            "description": altered(lambda f: f["streams"][0].update(color_transfer="other")),
            "sync": altered(lambda f: f["streams"][1].update(start_time="0.0")),
            "all moved far": self.moved(0.5),
            "length": altered(lambda f: f["format"].update(duration="3")),
            "chapters": altered(lambda f: f["chapters"].append({})),
            "pictures": patch.object(embed, "_pictures", side_effect=["a", "b"]),
            "text": patch.object(embed, "read_srt", side_effect=[NEW, [NEW[0]]]),
            "times": patch.object(embed, "read_srt", side_effect=[NEW, [Block(b.start + 1, b.end + 1, b.text) for b in NEW]]),
            "space": patch.object(embed.shutil, "disk_usage", return_value=SimpleNamespace(free=1000)),
            "changed meanwhile": patch.object(embed, "signature_of", side_effect=[1, 2]),
            "empty": patch.object(embed, "read_srt", return_value=[LATE]),
            "open elsewhere": patch.object(embed.os, "replace", side_effect=self.refuse_the_video),
        }
        for name, doubt in doubts.items():
            with self.subTest(name), doubt, self.assertRaises(CannotEmbed):
                embed_video(video, output_of(video))
            self.assert_untouched(video, before)

    def test_ffmpeg_failure_and_stop_leave_the_video_alone(self):
        video = self.video()
        before = video.read_bytes()
        stop = threading.Event()
        stop.set()
        with self.assertRaises(Stopped):
            embed_video(video, output_of(video), stop)
        self.assert_untouched(video, before)
        video.write_bytes(b"broken")
        run = embed_library(self.root, self.state, ["Show/A.mkv"])
        self.assertEqual((run.done, len(run.failed)), ([], 1))
        self.assert_untouched(video, b"broken")

    def test_library_continues_after_a_failure_and_remembers(self):
        good, bad, odd = self.video("A.mkv"), self.video("B.mkv"), self.video("C.mp4")
        leftover = good.with_name(f".Z{embed.WORKING}.mkv")
        leftover.write_bytes(b"half")
        names = embeddable(self.root, self.state)
        self.assertEqual(names, ["Show/A.mkv", "Show/B.mkv", "Show/C.mp4"])
        self.assertEqual(embeddable(self.root, self.state, "b.mkv"), ["Show/B.mkv"])
        output_of(bad).write_text("")
        seen = []
        run = embed_library(self.root, self.state, names, on_progress=lambda p: seen.append((p.done, p.total)))
        self.assertEqual((run.done, [n for n, _ in run.failed], seen),
                         (["Show/A.mkv", "Show/C.mp4"], ["Show/B.mkv"], [(0, 3), (1, 3), (2, 3)]))
        self.assertFalse(leftover.exists())
        state = json.loads((self.state / "state.json").read_text(encoding="utf-8"))
        self.assertEqual(state["Show/A.mkv"]["signature"], signature_of(good))  # so the next run passes over it
        self.assertEqual(embeddable(self.root, self.state), ["Show/B.mkv"])
        self.assertTrue(odd.exists())

    def test_changed_or_waiting_videos_are_not_offered(self):
        video = self.video()
        state = load_state(self.state)
        state["Show/A.mkv"]["open"] = "شك"
        save_state(self.state, state)
        self.assertEqual(embeddable(self.root, self.state), [])
        state["Show/A.mkv"]["open"] = ""
        save_state(self.state, state)
        video.write_bytes(b"another")
        self.assertEqual(embeddable(self.root, self.state), [])


if __name__ == "__main__":
    unittest.main()
