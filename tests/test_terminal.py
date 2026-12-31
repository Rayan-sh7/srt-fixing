import re
import unittest

from srt_fixing.embed import EmbedRun
from srt_fixing.library import Case, Reminder, Run, VideoResult
from srt_fixing.models import Note, Quality
from srt_fixing.terminal import OUTCOMES, SHOWN, case_text, embed_summary, summary

from .test_report import DOUBT, fixed


class Terminal(unittest.TestCase):
    def test_counts_and_numbers(self):
        run = Run("x", seconds=1260, unchanged=5, results=[
            fixed(), VideoResult("a.mkv", "healthy"), VideoResult("b.mkv", "review", DOUBT), VideoResult("d.mkv", "error", Note("boom", "boom"))])
        text = summary(run)
        for part in ("4 videos in 21 min", "Fixed 1 | Healthy 1 | Needs your decision 1 | Skipped 0 | Errors 1", "last check: 5",
                     "Show S01E09", "102.2s -> <0.1s off, 97% within 0.5s", "1 credit line removed", "b: doubtful", "d: boom"):
            self.assertIn(part, text)

    def test_long_lists_are_cut_and_counted(self):
        text = summary(Run("x", results=[VideoResult(f"{i}.mkv", "review", DOUBT) for i in range(200)]))
        self.assertEqual(text.count("doubtful"), SHOWN)
        self.assertIn(f"{200 - SHOWN} more", text)

    def test_nothing_new_stopped_and_reminders(self):
        self.assertIn("Nothing new", summary(Run("x", unchanged=80)))
        self.assertIn("Stopped early", summary(Run("x", stopped=True, results=[fixed()])))
        self.assertIn("Old: doubtful", summary(Run("x", reminders=[Reminder("Show/Old.mkv", DOUBT)])))

    def test_case_and_embedding(self):
        text = case_text(Case("k", "Show/A.mkv", DOUBT, True, Quality(5, 0.1), Quality(0.1, 0.9)), 3)
        for part in ("A  (3 left)", "doubtful", "5.0s -> 0.1s", "10% -> 90%"):
            self.assertIn(part, text)
        self.assertIn("no correction", case_text(Case("k", "a.mkv", DOUBT, False), 1))
        text = embed_summary(EmbedRun(done=["Show/A.mkv"], failed=[("Show/B.mkv", "not enough free space")], stopped=True))
        for part in ("into 1 video ", "B: not enough", "Stopped early"):
            self.assertIn(part, text)

    def test_no_arabic_reaches_the_terminal(self):
        run = Run("x", stopped=True, unchanged=1, reminders=[Reminder("o.mkv", DOUBT)],
                  results=[fixed(missing=[(0, 90)], notes=[DOUBT]), VideoResult("b.mkv", "review", DOUBT)])
        for text in (summary(run), case_text(Case("k", "a.mkv", DOUBT, False), 1), embed_summary(EmbedRun(stopped=True)), *OUTCOMES.values()):
            self.assertIsNone(re.search("[\u0600-\u06ff]", text), text)


if __name__ == "__main__":
    unittest.main()
