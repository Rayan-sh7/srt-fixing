import contextlib
import io
import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from srt_fixing import cli
from srt_fixing.embed import EmbedRun
from srt_fixing.library import Case, Line, Run, VideoResult
from srt_fixing.report import OUTCOMES

FIXED = VideoResult("Show/A.mkv", "fixed", "سبب", removed=[Line(61, "ترجمة فلان")])


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "media"
        self.root.mkdir()
        self.state = self.root / ".srt-fixing"
        self.replace("shutil.which", return_value="/bin/tool")

    def replace(self, name, **options):
        patcher = patch(f"srt_fixing.cli.{name}", **options)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def call(self, *words, answers=()):
        """Exit code, normal output and error output."""
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err), \
                patch("builtins.input", side_effect=[*answers, EOFError]):
            try:
                code = cli.main([str(w) for w in words])
            except SystemExit as leaving:
                code = leaving.code
        return code, out.getvalue(), err.getvalue()


class Check(Base):
    def setUp(self):
        super().setUp()
        self.run_library = self.replace("run_library", return_value=Run("r1", results=[FIXED]))

    def options(self):
        return self.run_library.call_args.args[:5]

    def test_folder_is_checked_and_details_are_saved(self):
        code, out, _ = self.call(self.root)
        self.assertEqual((code, self.options()), (0, (self.root, self.state, "", False, True)))
        self.assertIn("انصلحت: 1", out)
        self.assertIn(str(self.state / "runs" / "r1.txt"), out)
        self.assertIn("ترجمة فلان", (self.state / "runs" / "r1.txt").read_text(encoding="utf-8-sig"))

    def test_options(self):
        self.call("--all", "--only", "show", self.root, "--state", self.root / "other")
        self.assertEqual(self.options(), (self.root, self.root / "other", "show", True, True))

    def test_dry_run_prints_everything_and_saves_nothing(self):
        code, out, _ = self.call(self.root, "--dry-run")
        self.assertEqual((code, self.options()[4]), (0, False))
        self.assertIn("ترجمة فلان", out)
        self.assertIn("ما انكتب", out)
        self.assertFalse(self.state.exists())

    def test_exit_codes(self):
        self.run_library.return_value = Run("r", results=[VideoResult("a.mkv", "error", "boom")])
        self.assertEqual(self.call(self.root)[0], 1)
        self.run_library.return_value = Run("r", stopped=True)
        self.assertEqual(self.call(self.root)[0], 130)
        self.run_library.side_effect = PermissionError("read-only")
        code, _, err = self.call(self.root)
        self.assertEqual((code, "read-only" in err), (1, True))

    def test_waiting_decisions_are_pointed_out(self):
        self.run_library.return_value = Run("r", results=[VideoResult("a.mkv", "review", "شك")])
        self.assertIn("srt-fixing review", self.call(self.root)[1])
        self.assertNotIn("srt-fixing review", self.call(self.root, "--dry-run")[1])

    def test_one_video_needs_no_state(self):
        video = self.root / "A.mkv"
        video.write_bytes(b"video")
        check = self.replace("check_video", return_value=FIXED)
        code, out, _ = self.call(video)
        self.assertEqual((code, check.call_args.args), (0, (video, self.root, True)))
        self.assertIn("ترجمة فلان", out)
        check.return_value = VideoResult("A.mkv", "review", "شك", proposal="1\n")
        self.assertIn("المجلد", self.call(video)[1])
        self.run_library.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_wrong_use(self):
        other = self.root / "notes.txt"
        other.write_text("x")
        for words in ((self.root / "gone",), (other,), ("review", other), ("embed", other), ("check",)):
            self.assertEqual(self.call(*words)[0], 2, words)
        self.assertIn("يحتاج مجلد", self.call("embed", other)[2])
        self.assertEqual(self.call()[0], 2)
        self.run_library.assert_not_called()

    def test_missing_programs(self):
        with patch("srt_fixing.cli.shutil.which", side_effect=lambda name: None if name == "ffprobe" else name):
            code, _, err = self.call(self.root)
            self.assertEqual((code, "ffprobe" in err), (2, True))
            self.run_library.assert_not_called()
        with patch("srt_fixing.cli.shutil.which", side_effect=lambda name: None if name == "tesseract" else name):
            code, _, err = self.call(self.root)
            self.assertEqual((code, "tesseract" in err), (0, True))

    def test_ctrl_c_stops_in_order(self):
        def run(*args):
            signal.raise_signal(signal.SIGINT)
            return Run("r", stopped=args[5].is_set())
        self.run_library.side_effect = run
        before = signal.getsignal(signal.SIGINT)
        self.assertEqual(self.call(self.root)[0], 130)
        self.assertEqual(signal.getsignal(signal.SIGINT), before)


class Review(Base):
    def setUp(self):
        super().setUp()
        self.cases = [Case("k1", "A.mkv", "شك", True), Case("k2", "B.mkv", "ضعيف", False), Case("k3", "C.mkv", "ثالث", True)]
        self.replace("open_cases", side_effect=lambda *_: list(self.cases))
        self.decide = self.replace("decide", return_value="accepted")

    def decisions(self):
        return [call.args[2:] for call in self.decide.call_args_list]

    def test_each_case_is_asked_once(self):
        code, out, _ = self.call("review", self.root, answers=["a", "x", "i", ""])
        self.assertEqual((code, self.decisions()), (0, [("k1", True), ("k2", False)]))  # Enter leaves the third
        self.assertIn(OUTCOMES["accepted"], out)

    def test_accepting_is_not_possible_without_a_correction(self):
        self.cases = self.cases[1:2]
        self.call("review", self.root, answers=["a", ""])
        self.assertEqual(self.decisions(), [])

    def test_quitting(self):
        self.assertEqual(self.call("review", self.root, answers=["q"])[0], 0)
        self.assertEqual(self.call("review", self.root)[0], 0)  # no terminal to answer from
        self.assertEqual(self.decisions(), [])

    def test_nothing_waits(self):
        self.cases = []
        self.assertIn("ما فيه", self.call("review", self.root)[1])


class Embed(Base):
    def setUp(self):
        super().setUp()
        (self.root / "A.mkv").write_bytes(b"x" * 1000)
        self.embeddable = self.replace("embeddable", return_value=["A.mkv"])
        self.embed = self.replace("embed_library", return_value=EmbedRun(done=["A.mkv"]))

    def test_only_a_clear_yes_starts_it(self):
        for answers in ([], [""], ["n"], ["لا"]):
            self.assertEqual(self.call("embed", self.root, answers=answers)[0], 0)
        self.embed.assert_not_called()
        code, out, _ = self.call("embed", self.root, "--only", "a", answers=["y"])
        self.assertEqual((code, self.embed.call_args.args[:3]), (0, (self.root, self.state, ["A.mkv"])))
        self.assertEqual(self.embeddable.call_args.args[2], "a")
        self.assertIn("اندمجت", out)

    def test_yes_skips_the_question(self):
        self.embed.return_value = EmbedRun(failed=[("A.mkv", "سبب")])
        self.assertEqual(self.call("embed", self.root, "--yes")[0], 1)
        self.embed.return_value = EmbedRun(stopped=True)
        self.assertEqual(self.call("embed", self.root, "--yes")[0], 130)

    def test_nothing_ready(self):
        self.embeddable.return_value = []
        self.assertEqual(self.call("embed", self.root)[0], 0)
        self.embed.assert_not_called()


if __name__ == "__main__":
    unittest.main()
