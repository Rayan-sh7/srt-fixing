import json
import tempfile
import threading
import unittest
from concurrent.futures import Future
from concurrent.futures.process import BrokenProcessPool
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from srt_fixing import library, pipeline
from srt_fixing.library import Progress, VideoResult, check_video, decide, open_cases, run_library
from srt_fixing.models import Block, Note, Track
from srt_fixing.tracks import EMBED_TITLE, read_srt, write_srt

from .synthetic import episode, retime
from .test_reference import speech_for

ENGLISH = Track(2, "subrip", "eng", "", False, False)
ARABIC = Track(3, "subrip", "ara", "", False, False)
SECOND = Track(4, "subrip", "ara", "", False, False)


class InlinePool:
    """Runs jobs at once, in this process, so patches apply."""
    def submit(self, function, *args):
        future = Future()
        try:
            future.set_result(function(*args))
        except Exception as error:
            future.set_exception(error)
        return future

    def shutdown(self, **_):
        pass


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root, self.state = Path(folder.name) / "media", Path(folder.name) / "state"
        (self.root / "Show").mkdir(parents=True)
        self.reference, self.truth = episode(80)
        self.speech = speech_for(self.reference)
        self.inside = {2: self.reference, 3: retime(self.truth, lambda t: t + 30)}
        self.tracks = [ENGLISH, ARABIC]
        for name, value in {
            "list_tracks": lambda video: self.tracks, "video_duration": lambda video: 5000.0,
            "extract_tracks": self.extract, "detect_speech": lambda video, track: self.speech, "pick_audio": lambda video: 0,
        }.items():
            patcher = patch.object(library, name, value)
            patcher.start()
            self.addCleanup(patcher.stop)

    def extract(self, video, tracks, outdir):
        files = {t.index: outdir / f"{t.index}.srt" for t in tracks}
        for index, path in files.items():
            write_srt(path, self.inside[index])
        return files

    def video(self, name="Show/A.mkv"):
        path = self.root / name
        path.parent.mkdir(exist_ok=True)
        path.write_bytes(b"video")
        return path

    def run_all(self, **options):
        return run_library(self.root, self.state, pool=InlinePool(), **options)


class CheckVideo(Base):
    def test_fixed_video_gets_a_file_and_keeps_its_original(self):
        video = self.video()
        result = check_video(video, self.root)
        self.assertEqual((result.status, result.path), ("fixed", "Show/A.mkv"), result.reason)
        output = video.with_name("A.fixed.ar.srt")
        self.assertEqual(result.output, "Show/A.fixed.ar.srt")
        self.assertEqual([b.text for b in read_srt(output)], [b.text for b in self.truth])
        self.assertEqual(video.read_bytes(), b"video")
        self.assertGreater(result.before.median, 1)
        self.assertLess(result.after.median, 0.5)
        self.assertGreater(result.after.within, 0.7)  # the invented translator differs on purpose in the rest
        self.assertLess(result.before.within, 0.1)

    def test_dry_run_writes_nothing(self):
        video = self.video()
        self.assertEqual(check_video(video, self.root, write=False).status, "fixed")
        self.assertEqual([p.name for p in video.parent.iterdir()], ["A.mkv"])

    def test_skips(self):
        video = self.video()
        self.tracks = [ENGLISH]
        self.assertEqual(check_video(video, self.root).status, "skipped")
        self.tracks = [ARABIC]  # no English, and 30 s off the speech
        self.assertEqual(check_video(video, self.root).status, "skipped")
        self.inside[3] = self.truth
        self.assertEqual(check_video(video, self.root).status, "healthy")

    def test_right_track_wins_and_the_rest_are_mentioned(self):
        self.tracks = [ENGLISH, ARABIC, SECOND, replace(SECOND, index=5)]
        self.inside[4] = episode(81)[1]
        self.inside[5] = [Block(b.start, b.end, "چیزی که می‌خواهی اینجاست") for b in self.truth]
        result = check_video(self.video(), self.root)
        self.assertEqual(result.status, "fixed")
        self.assertEqual(len(result.notes), 2, result.notes)

    def test_a_healthy_track_is_preferred(self):
        self.tracks = [ENGLISH, ARABIC, SECOND]
        self.inside[4] = self.truth
        self.assertEqual(check_video(self.video(), self.root).status, "healthy")

    def test_result_that_is_inside_already_is_not_written_again(self):
        ours = replace(SECOND, title=EMBED_TITLE)
        self.tracks = [ENGLISH, ARABIC, ours]
        self.inside[4] = self.truth
        self.assertEqual(check_video(self.video(), self.root).status, "fixed")  # another result than this one
        self.inside[4] = read_srt(self.root / "Show/A.fixed.ar.srt")[:-1]
        (self.root / "Show/A.fixed.ar.srt").unlink()
        self.assertEqual(check_video(self.video(), self.root).status, "healthy")
        self.assertEqual([p.name for p in (self.root / "Show").iterdir()], ["A.mkv"])

    def test_english_pictures_that_nobody_could_read_are_mentioned(self):
        self.tracks = [replace(ENGLISH, codec="hdmv_pgs_subtitle"), ARABIC]
        silent = [Block(b.start, b.end, "") for b in self.reference]
        with patch.object(library, "read_pgs", return_value=silent), patch.object(library, "find_tesseract", return_value=None):
            result = check_video(self.video(), self.root)
        self.assertEqual((result.status, result.unread, len(result.notes)), ("fixed", True, 1))
        with patch.object(library, "read_pgs", return_value=self.reference), patch.object(library, "find_tesseract", return_value="/bin/t"):
            self.assertFalse(check_video(self.video(), self.root).unread)

    def test_only_persian_is_skipped(self):
        self.inside[3] = [Block(b.start, b.end, "چیزی که می‌خواهی اینجاست") for b in self.truth]
        self.assertEqual(check_video(self.video(), self.root).status, "skipped")

    def test_loose_subtitle_is_used(self):
        video = self.video()
        self.tracks = [ENGLISH]
        loose = video.with_name("A.ar.srt")
        write_srt(loose, self.inside[3])
        before = loose.read_bytes()
        self.assertEqual(check_video(video, self.root).status, "fixed")
        self.assertEqual(loose.read_bytes(), before)

    def test_failure_is_a_result_not_a_crash(self):
        with patch.object(library, "list_tracks", side_effect=RuntimeError("boom")):
            result = check_video(self.video(), self.root)
        self.assertEqual(result.status, "error")
        self.assertIn("boom", result.reason.en)


class RunLibrary(Base):
    def test_unchanged_videos_are_skipped_until_forced(self):
        self.video("Show/A.mkv"), self.video("Show/B.mkv")
        self.assertEqual((len(self.run_all().results), self.run_all().unchanged), (2, 2))
        self.assertEqual(len(self.run_all(force=True).results), 2)
        write_srt(self.root / "Show/A.ar.srt", self.truth)
        self.assertEqual([r.path for r in self.run_all().results], ["Show/A.mkv"])

    def test_errors_are_tried_again(self):
        self.video()
        with patch.object(library, "list_tracks", side_effect=RuntimeError("boom")):
            self.run_all()
        self.assertEqual(self.run_all().results[0].status, "fixed")

    def test_name_filter_and_hidden_files(self):
        self.video("Show/A.mkv"), self.video("Other One/B.mkv"), self.video("Show/._A.mkv")
        self.assertEqual([r.path for r in self.run_all(only="other one").results], ["Other One/B.mkv"])

    def test_stopping_keeps_finished_work_for_next_time(self):
        for name in "ABCDEF":
            self.video(f"Show/{name}.mkv")
        stop = threading.Event()
        def stop_after_first(progress: Progress):
            if progress.done:
                stop.set()
        first = self.run_all(stop=stop, on_progress=stop_after_first)
        self.assertTrue(first.stopped)
        second = self.run_all()
        self.assertEqual(len(first.results) + len(second.results), 6)

    def test_dead_worker_does_not_end_the_run(self):
        class DeadPool(InlinePool):
            def submit(self, *_):
                future = Future()
                future.set_exception(BrokenProcessPool("killed"))
                return future
        for name in "ABCDE":
            self.video(f"Show/{name}.mkv")
        with patch.object(library, "_new_pool", return_value=InlinePool()):
            run = run_library(self.root, self.state, pool=DeadPool())
        self.assertEqual([r.status for r in run.results], ["error"] * 3 + ["fixed"] * 2)
        self.assertEqual(len(self.run_all().results), 3)  # the lost ones are tried again

    def test_open_questions_are_repeated_until_solved(self):
        self.video()
        wrong, right = episode(81)[1], self.inside[3]
        self.inside[3] = wrong
        self.assertEqual(self.run_all().results[0].status, "review")
        again = self.run_all()
        self.assertEqual((again.results, again.unchanged), ([], 1))
        self.assertEqual([line.path for line in again.reminders], ["Show/A.mkv"])
        self.inside[3] = right
        solved = self.run_all(force=True)
        self.assertEqual((solved.results[0].status, solved.reminders, self.run_all().reminders), ("fixed", [], []))

    def test_every_run_is_written_down(self):
        self.video()
        run = self.run_all()
        saved = json.loads((self.state / "runs" / f"{run.id}.json").read_text(encoding="utf-8"))
        self.assertEqual([r["path"] for r in saved["results"]], ["Show/A.mkv"])

    def test_a_run_without_results_is_not_written_down(self):
        self.video()
        stop = threading.Event()
        stop.set()
        self.assertTrue(self.run_all(stop=stop).stopped)
        self.assertFalse(self.state.exists())

    def test_dry_run_leaves_nothing_behind(self):
        self.video()
        run = self.run_all(write=False)
        self.assertEqual(run.results[0].status, "fixed")
        self.assertFalse(self.state.exists())
        self.assertEqual([p.name for p in (self.root / "Show").iterdir()], ["A.mkv"])

    def test_missing_library_keeps_state(self):
        self.video()
        self.run_all()
        saved = (self.state / "state.json").read_text(encoding="utf-8")
        with self.assertRaises(FileNotFoundError):
            run_library(self.root / "gone", self.state, pool=InlinePool())
        self.assertEqual((self.state / "state.json").read_text(encoding="utf-8"), saved)

    def test_damaged_state_starts_fresh(self):
        self.video()
        self.run_all()
        (self.state / "state.json").write_text("{broken")
        self.assertEqual(len(self.run_all().results), 1)
        json.loads((self.state / "state.json").read_text(encoding="utf-8"))


class Decisions(Base):
    def setUp(self):
        super().setUp()
        self.file = self.video()
        self.output = self.file.with_name("A.fixed.ar.srt")
        with patch.object(pipeline, "problems", return_value=[Note("doubtful", "شك")]):
            self.run_all()
        self.case, = open_cases(self.root, self.state)

    def decide(self, accept, key=None):
        return decide(self.root, self.state, key or self.case.key, accept)

    def test_accepting_writes_the_file_and_ends_the_case(self):
        self.assertFalse(self.output.exists())
        self.assertEqual((self.case.path, self.case.reason.ar, self.case.acceptable), ("Show/A.mkv", "شك", True))
        self.assertGreater(self.case.before.median, self.case.after.median)
        self.assertEqual(self.decide(True), "accepted")
        self.assertEqual([b.text for b in read_srt(self.output)], [b.text for b in self.truth])
        self.assertEqual((open_cases(self.root, self.state), self.decide(True)), ([], "gone"))
        again = self.run_all()
        self.assertEqual((again.unchanged, again.reminders), (1, []))

    def test_ignoring_writes_nothing_until_the_subtitle_changes(self):
        self.assertEqual(self.decide(False), "ignored")
        self.assertEqual(self.run_all().reminders, [])
        self.assertFalse(self.output.exists())
        self.assertEqual(list((self.state / "proposals").iterdir()), [])
        write_srt(self.file.with_name("A.ar.srt"), self.inside[3])
        self.assertEqual(len(self.run_all().results), 1)

    def test_nothing_is_written_for_a_changed_video_or_an_unknown_key(self):
        self.assertEqual(self.decide(True, "../../etc"), "gone")
        self.file.write_bytes(b"another video")
        self.assertEqual(self.decide(True), "changed")
        self.assertFalse(self.output.exists())

    def test_without_a_correction_only_ignoring_is_possible(self):
        self.inside[3] = episode(81)[1]
        self.run_all(force=True)
        case, = open_cases(self.root, self.state)
        self.assertFalse(case.acceptable)
        self.assertEqual((self.decide(True), self.decide(False)), ("gone", "ignored"))

    def test_deleted_video_asks_nothing(self):
        self.file.unlink()
        self.assertEqual(open_cases(self.root, self.state), [])


if __name__ == "__main__":
    unittest.main()
