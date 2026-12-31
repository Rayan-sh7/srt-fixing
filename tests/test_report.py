import unittest

from srt_fixing.embed import EmbedRun
from srt_fixing.library import Case, Line, Reminder, Run, VideoResult
from srt_fixing.models import Quality
from srt_fixing.report import OUTCOMES, SHOWN, case_text, clock, details, embed_summary, summary


def fixed(name="Show/Show S01E09.mkv", **changes):
    values = dict(path=name, status="fixed", reason="السرعة غلط (تصحيحها 0.9145)", before=Quality(102.2, 0.03),
                  after=Quality(0.04, 0.97), blocks=645, moved=640, removed=[Line(61, "ترجمة\nفلان <b>")],
                  uncertain=[Line(43, "سطر مشكوك")] * 19, audio_offset=0.05, output="Show/x.fixed.ar.srt")
    return VideoResult(**{**values, **changes})


class Summary(unittest.TestCase):
    def test_counts_and_numbers(self):
        run = Run("20261224-120000", seconds=1260, unchanged=5, results=[
            fixed(), VideoResult("a.mkv", "healthy"), VideoResult("b.mkv", "review", "الترجمة لا تطابق هذه الحلقة"),
            VideoResult("c.mkv", "skipped", "بدون ترجمة إنجليزية"), VideoResult("d <1>.mkv", "error", "boom")])
        text = summary(run)
        for part in ("انصلحت: 1", "سليمة: 1", "تحتاج قرارك: 1", "متروكة: 1", "خطأ: 1", "ما تغيرت من آخر فحص: 5", "21 دقيقة",
                     "Show S01E09", "102.2 ث ← 0.0 ث", "3% ← 97%", "640 من 645", "أسطر محذوفة: 1", "عالية (19 ", "d <1>"):
            self.assertIn(part, text)

    def test_confidence_levels(self):
        for doubtful, word in ((10, "عالية"), (60, "متوسطة"), (200, "منخفضة")):
            self.assertIn(word, summary(Run("x", results=[fixed(uncertain=[Line(1, "س")] * doubtful)])))

    def test_long_lists_are_cut_and_counted(self):
        results = [fixed(f"Show/{'طويل' * 30} {i}.mkv") for i in range(120)]
        results += [VideoResult(f"R/{'x' * 120}{i}.mkv", "review", "سبب " * 40) for i in range(200)]
        text = summary(Run("x", results=results))
        self.assertEqual(text.count("• x"), SHOWN - 5)  # five fixed ones come first
        self.assertIn(f"الباقي في التفاصيل ({120 + 200 - SHOWN})", text)

    def test_nothing_to_do_and_stopped(self):
        self.assertIn("ما فيه جديد", summary(Run("x", unchanged=80)))
        self.assertIn("توقف قبل ما يكمل", summary(Run("x", stopped=True, results=[fixed()])))

    def test_missing_parts_and_reminders_are_shown(self):
        run = Run("x", unchanged=3, reminders=[Reminder("Show/Old.mkv", "الترجمة لا تطابق هذه الحلقة")],
                  results=[fixed(missing=[(0, 90)]), VideoResult("h.mkv", "healthy", missing=[(5, 30)])])
        text = summary(run)
        for part in ("بدون ترجمة عربية: 0:00:00 إلى 0:01:30", "فيها أجزاء بدون ترجمة عربية: 2", "من قبل", "Old", "لا تطابق"):
            self.assertIn(part, text)
        self.assertIn("0:00:05 إلى 0:00:30", details(run))
        self.assertIn("Show/Old.mkv", details(run))
        self.assertIn("Old", summary(Run("x", unchanged=3, reminders=run.reminders)))

    def test_credits_only(self):
        text = summary(Run("x", results=[fixed(moved=0, uncertain=[], reason="التوقيت سليم، انحذفت أسطر الحقوق فقط")]))
        self.assertNotIn("بلوكات تغير توقيتها", text)


class Details(unittest.TestCase):
    def test_every_removed_and_doubtful_line_is_there(self):
        run = Run("x", results=[fixed(reference_shift=-11.9, notes=["المسار 9: الترجمة لا تطابق هذه الحلقة"])])
        text = details(run)
        for part in ("0:01:01", "ترجمة / فلان <b>", "0:00:43", "سطر مشكوك", "المسار 9", "11.9", "Show/x.fixed.ar.srt"):
            self.assertIn(part, text)

    def test_case(self):
        text = case_text(Case("k", "Show/A <1>.mkv", "شك", True, Quality(5, 0.1), Quality(0.1, 0.9)), 3)
        for part in ("A <1>", "شك", "باقي 3", "5.0 ث ← 0.1 ث", "10% ← 90%"):
            self.assertIn(part, text)
        self.assertIn("ما فيه تصحيح جاهز", case_text(Case("k", "a.mkv", "شك", False), 1))

    def test_embedding(self):
        text = embed_summary(EmbedRun(done=["Show/A.mkv"], failed=[("Show/B <1>.mkv", "المساحة الفارغة ما تكفي")], stopped=True))
        for part in ("في 1 فيديو", "B <1>: المساحة", "توقف قبل ما يكمل"):
            self.assertIn(part, text)

    def test_nothing_is_left_from_the_chat_version(self):
        run = Run("x", stopped=True, results=[fixed(removed=[]), VideoResult("b.mkv", "review", "شك")])
        for text in (summary(run), details(run), case_text(Case("k", "a.mkv", "شك", False), 1), embed_summary(EmbedRun(stopped=True)),
                     *OUTCOMES.values()):
            self.assertNotRegex(text, r"/sync|</?b>|&lt;")

    def test_clock(self):
        self.assertEqual(clock(3725.4), "1:02:05")


if __name__ == "__main__":
    unittest.main()
