import unittest
from html.parser import HTMLParser
from pathlib import Path

from srt_fixing.library import Line, Reminder, Run, VideoResult
from srt_fixing.models import Note, Quality
from srt_fixing.report import clock, count, page
from srt_fixing.system import quoted

DOUBT = Note("doubtful", "شك")
VOID = {"meta", "input", "br", "link", "img"}


def fixed(name="Show/Show S01E09.mkv", **changes):
    values = dict(path=name, status="fixed", reason=Note("wrong speed (x0.9145)", "السرعة غلط (تصحيحها 0.9145)"), before=Quality(102.2, 0.03),
                  after=Quality(0.04, 0.97), blocks=645, moved=640, removed=[Line(61, "ترجمة\nفلان <b>")],
                  uncertain=[Line(43, "سطر مشكوك")] * 19, audio_offset=0.05, output="Show/x.fixed.ar.srt", duration=2600)
    return VideoResult(**{**values, **changes})


class Reader(HTMLParser):
    """Collects the visible text and checks that every element is closed."""
    def __init__(self, text):
        super().__init__()
        self.open, self.words, self.tags, self.quiet = [], [], [], False
        self.feed(text)

    def handle_starttag(self, tag, attrs):
        self.tags.append((tag, dict(attrs)))
        if tag not in VOID:
            self.open.append(tag)

    def handle_endtag(self, tag):
        while self.open and self.open[-1] == "th" != tag:  # may be left open in HTML
            self.open.pop()
        assert self.open and self.open.pop() == tag, tag

    def handle_data(self, data):
        if not self.open or self.open[-1] not in ("style", "script"):
            self.words.append(data)

    @property
    def text(self):
        return " ".join("".join(self.words).split())

    def marks(self, kind):
        return [a for _, a in self.tags if a.get("class") == f"mark {kind}"]


def read(*results, folder=Path("/media"), dry=False, **run):
    return Reader(page(Run("x", results=list(results), **run), folder, dry))


class Page(unittest.TestCase):
    def test_counts_and_numbers(self):
        found = read(fixed(), VideoResult("a.mkv", "healthy"), VideoResult("b.mkv", "review", DOUBT),
                     VideoResult("c.mkv", "skipped", DOUBT), VideoResult("d <1>.mkv", "error", Note("boom", "boom")), seconds=1260, unchanged=5)
        self.assertEqual(found.open, [])
        for part in ("انصلحت ترجمة فيديو واحد", "5 فيديوهات في 21 دقيقة", "5 فيديوهات بدون تغيير", "Show S01E09", "3% ← 97%",
                     "من 102.2 ث إلى أقل من 0.1 ث", "640 من 645", "عالية، والمشكوك فيه 19", "d <1>", "x.fixed.ar.srt"):
            self.assertIn(part, found.text)

    def test_every_removed_and_doubtful_line_is_there_and_on_the_timeline(self):
        found = read(fixed(reference_shift=-11.9, notes=[DOUBT], missing=[(0, 90)]))
        for part in ("0:01:01", "ترجمة فلان <b>", "0:00:43", "سطر مشكوك", "-11.9", "ملاحظةشك", "0:00:00 – 0:01:30"):
            self.assertIn(part, found.text)
        self.assertEqual([len(found.marks(kind)) for kind in ("cut", "doubt", "gap")], [1, 19, 1])
        rows = {a["data-line"] for tag, a in found.tags if tag == "tr" and "data-line" in a}
        self.assertEqual({a["data-line"] for kind in ("cut", "doubt") for a in found.marks(kind)}, rows)
        self.assertEqual(read(fixed(duration=0)).marks("cut"), [])

    def test_marks_stay_inside_the_timeline(self):
        found = read(fixed(duration=100, removed=[Line(500, "بعد النهاية")], missing=[(90, 400)]))
        self.assertIn("left:100.00%", found.marks("cut")[0]["style"])
        self.assertIn("width:10.00%", found.marks("gap")[0]["style"])

    def test_text_from_files_cannot_become_part_of_the_page(self):
        nasty = '"><script>alert(1)</script>{{FACTS}}'
        text = page(Run("x", results=[fixed(f"Show/{nasty}.mkv", removed=[Line(1, nasty)], reason=Note(nasty, nasty))]), Path(f"/m/{nasty}"))
        self.assertEqual(text.count("<script"), 1)
        self.assertEqual(Reader(text).open, [])
        self.assertIn("{{FACTS}}", text)
        self.assertNotIn("{{FACTS}}", page(Run("x", results=[fixed()]), None))

    def test_confidence_levels(self):
        for doubtful, word in ((10, "عالية"), (60, "متوسطة"), (200, "منخفضة")):
            self.assertIn(word, read(fixed(uncertain=[Line(1, "س")] * doubtful)).text)

    def test_only_credits_removed(self):
        text = read(fixed(moved=0, uncertain=[])).text
        self.assertNotIn("أسطر تغير وقتها", text)
        self.assertNotIn("97%", text)

    def test_waiting_videos_say_what_to_run(self):
        found = read(VideoResult("b.mkv", "review", DOUBT), reminders=[Reminder("Old.mkv", DOUBT)], folder=Path("/My Films"))
        for part in ("تحتاج قرارك 2", f"srt-fixing review {quoted(Path('/My Films'))}", "Old", "من فحص سابق"):
            self.assertIn(part, found.text)
        self.assertIn("افحص المجلد كامل", read(VideoResult("b.mkv", "review", DOUBT), folder=None).text)

    def test_dry_and_stopped_runs_say_so(self):
        self.assertIn("ما انكتب أي ملف", read(fixed(), dry=True).text)
        self.assertIn("توقف الفحص", read(fixed(), stopped=True).text)
        self.assertNotIn("توقف الفحص", read(fixed()).text)

    def test_page_needs_nothing_from_outside(self):
        text = page(Run("x", results=[fixed()]), None)
        self.assertNotRegex(text, r"https?://|<link|@import|url\(")

    def test_words(self):
        self.assertEqual(clock(3725.4), "1:02:05")
        self.assertEqual([count(n, "واحد", "اثنين", "كتب", "كتاب") for n in (1, 2, 3, 10, 11, 103, 0)],
                         ["واحد", "اثنين", "3 كتب", "10 كتب", "11 كتاب", "103 كتب", "0 كتاب"])


if __name__ == "__main__":
    unittest.main()
