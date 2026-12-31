import contextlib
import io
import signal
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest.mock import patch

from srt_fixing import cli
from srt_fixing.embed import EmbedRun
from srt_fixing.library import Case, Line, Run, VideoResult
from srt_fixing.models import Note
from srt_fixing.terminal import OUTCOMES

FIXED = VideoResult("Show/A.mkv", "fixed", Note("reason", "سبب"), removed=[Line(61, "ترجمة فلان")])


class Base(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name).resolve() / "media"
        self.temp = self.root.with_name("temp")
        self.root.mkdir()
        self.state = self.root / ".srt-fixing"
        self.replace("tempfile.gettempdir", return_value=str(self.temp))
        self.browser = self.replace("webbrowser.open")
        self.replace("shutil.which", return_value="/bin/tool")
        self.install = self.replace("install")  # nothing is ever installed by a test
        self.replace("refresh_path")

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

    def test_folder_is_checked_and_the_report_is_saved(self):
        code, out, _ = self.call(self.root)
        self.assertEqual((code, self.options()), (0, (self.root, self.state, "", False, True)))
        self.assertIn("Fixed 1", out)
        report = self.state / "runs" / "r1.html"
        self.assertIn(report.as_uri(), out)
        self.assertIn("ترجمة فلان", report.read_text(encoding="utf-8"))
        self.browser.assert_not_called()

    def test_opening_the_report(self):
        self.call(self.root, "--open")
        self.browser.assert_called_once_with((self.state / "runs" / "r1.html").as_uri())

    def test_nothing_new_needs_no_report(self):
        self.run_library.return_value = Run("r1", unchanged=3)
        self.assertNotIn("report", self.call(self.root)[1])
        self.assertFalse(self.state.exists())

    def test_options(self):
        self.call("--all", "--only", "show", self.root, "--state", self.root / "other")
        self.assertEqual(self.options(), (self.root, self.root / "other", "show", True, True))

    def test_dry_run_leaves_the_library_alone(self):
        code, out, _ = self.call(self.root, "--dry-run")
        self.assertEqual((code, self.options()[4]), (0, False))
        self.assertIn("ترجمة فلان", (self.temp / "srt-fixing-r1.html").read_text(encoding="utf-8"))
        self.assertIn("nothing was written", out)
        self.assertFalse(self.state.exists())

    def test_exit_codes(self):
        self.run_library.return_value = Run("r", results=[VideoResult("a.mkv", "error", Note("boom", "boom"))])
        self.assertEqual(self.call(self.root)[0], 1)
        self.run_library.return_value = Run("r", stopped=True)
        self.assertEqual(self.call(self.root)[0], 130)
        self.run_library.side_effect = PermissionError("read-only")
        code, _, err = self.call(self.root)
        self.assertEqual((code, "read-only" in err), (1, True))

    def test_waiting_decisions_are_pointed_out(self):
        self.run_library.return_value = Run("r", results=[VideoResult("a.mkv", "review", Note("doubtful", "شك"))])
        self.assertIn("srt-fixing review FOLDER", self.call(self.root)[1])
        self.assertIn("check the whole folder", self.call(self.root, "--dry-run")[1])

    def test_one_video_needs_no_state(self):
        video = self.root / "A.mkv"
        video.write_bytes(b"video")
        check = self.replace("check_video", return_value=FIXED)
        code, out, _ = self.call(video)
        self.assertEqual((code, check.call_args.args), (0, (video, self.root, True)))
        self.assertIn("Fixed 1", out)
        self.assertEqual(len(list(self.temp.iterdir())), 1)
        check.return_value = VideoResult("A.mkv", "review", Note("doubtful", "شك"), proposal="1\n")
        self.assertIn("check the whole folder", self.call(video)[1])
        self.run_library.assert_not_called()
        self.assertFalse(self.state.exists())

    def test_wrong_use(self):
        other = self.root / "notes.txt"
        other.write_text("x")
        for words in ((self.root / "gone",), (other,), ("review", other), ("embed", other), ("check",)):
            self.assertEqual(self.call(*words)[0], 2, words)
        self.assertIn("needs a folder", self.call("embed", other)[2])
        self.assertEqual(self.call()[0], 2)
        self.run_library.assert_not_called()

    def test_tesseract_is_suggested_only_when_a_video_needs_it(self):
        how = self.replace("manual_install", side_effect=lambda names: f"how to get {names}")
        self.assertNotIn("tesseract", "".join(self.call(self.root)[1:]))
        self.run_library.return_value = Run("r", results=[FIXED, replace(FIXED, unread=True)])
        code, out, _ = self.call(self.root)
        self.assertEqual((code, "how to get ['tesseract']" in out, "1 video has" in out), (0, True, True))
        how.assert_called_once()
        self.assertIn("again with --all", out)
        video = self.root / "A.mkv"
        video.write_bytes(b"video")
        self.replace("check_video", return_value=replace(FIXED, unread=True))
        self.assertIn("check again.", self.call(video)[1])  # a single video is always checked
        self.install.assert_not_called()

    def test_ctrl_c_stops_in_order(self):
        def run(*args):
            signal.raise_signal(signal.SIGINT)
            return Run("r", stopped=args[5].is_set())
        self.run_library.side_effect = run
        before = signal.getsignal(signal.SIGINT)
        self.assertEqual(self.call(self.root)[0], 130)
        self.assertEqual(signal.getsignal(signal.SIGINT), before)


class Installing(Base):
    def setUp(self):
        super().setUp()
        self.run_library = self.replace("run_library", return_value=Run("r1", results=[FIXED]))
        self.present = {"ffmpeg"}  # ffprobe is not there
        self.replace("shutil.which", side_effect=lambda name: name if name in self.present else None)
        self.commands = self.replace("install_commands", return_value=[["brew", "install", "ffmpeg"]])
        self.replace("manual_install", return_value="do it by hand")
        self.watched = self.replace("_someone_is_there", return_value=True)

    def test_after_a_yes_it_installs_and_goes_on(self):
        self.install.side_effect = lambda command: self.present.add("ffprobe")
        code, out, _ = self.call(self.root, answers=["y"])
        self.install.assert_called_once_with(["brew", "install", "ffmpeg"])
        self.assertEqual((code, self.run_library.call_count), (0, 1))
        self.assertIn("brew install ffmpeg", out)  # shown before asking
        self.assertEqual(self.commands.call_args.args[0], ["ffmpeg"])
        self.assertNotIn("tesseract", out)

    def test_only_a_clear_yes_installs(self):
        for answers in ([], [""], ["n"]):
            code, _, err = self.call(self.root, answers=answers)
            self.assertEqual((code, "do it by hand" in err), (2, True))
        self.install.assert_not_called()
        self.run_library.assert_not_called()

    def test_a_failed_installation_is_not_hidden(self):
        code, _, err = self.call(self.root, answers=["y"])
        self.assertEqual((code, self.install.call_count), (2, 1))
        self.assertIn("still missing", err)

    def test_nobody_to_ask_or_no_installer(self):
        self.watched.return_value = False
        self.assertEqual(self.call(self.root, answers=["y"])[0], 2)
        self.watched.return_value = True
        self.commands.return_value = []
        code, _, err = self.call(self.root, answers=["y"])
        self.assertEqual((code, "do it by hand" in err), (2, True))
        self.install.assert_not_called()

class Review(Base):
    def setUp(self):
        super().setUp()
        self.cases = [Case("k1", "A.mkv", Note("doubtful", "شك"), True), Case("k2", "B.mkv", Note("doubtful", "شك"), False), Case("k3", "C.mkv", Note("doubtful", "شك"), True)]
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
        self.assertIn("Nothing is waiting", self.call("review", self.root)[1])


class Embed(Base):
    def setUp(self):
        super().setUp()
        (self.root / "A.mkv").write_bytes(b"x" * 1000)
        self.embeddable = self.replace("embeddable", return_value=["A.mkv"])
        self.embed = self.replace("embed_library", return_value=EmbedRun(done=["A.mkv"]))

    def test_only_a_clear_yes_starts_it(self):
        for answers in ([], [""], ["n"], ["ok"]):
            self.assertEqual(self.call("embed", self.root, answers=answers)[0], 0)
        self.embed.assert_not_called()
        code, out, _ = self.call("embed", self.root, "--only", "a", answers=["y"])
        self.assertEqual((code, self.embed.call_args.args[:3]), (0, (self.root, self.state, ["A.mkv"])))
        self.assertEqual(self.embeddable.call_args.args[2], "a")
        self.assertIn("Embedded into 1", out)

    def test_yes_skips_the_question(self):
        self.embed.return_value = EmbedRun(failed=[("A.mkv", "reason")])
        self.assertEqual(self.call("embed", self.root, "--yes")[0], 1)
        self.embed.return_value = EmbedRun(stopped=True)
        self.assertEqual(self.call("embed", self.root, "--yes")[0], 130)

    def test_nothing_ready(self):
        self.embeddable.return_value = []
        self.assertEqual(self.call("embed", self.root)[0], 0)
        self.embed.assert_not_called()


if __name__ == "__main__":
    unittest.main()
