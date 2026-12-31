import tempfile
import unittest
from pathlib import Path

from srt_fixing.models import Block, Track
from srt_fixing.tracks import (
    arabic_tracks, find_external_subs, format_srt, is_arabic, is_sound_only, parse_srt,
    pick_reference, read_srt, write_srt,
)


def track(index, codec="subrip", language="eng", title="", forced=False, sdh=False):
    return Track(index, codec, language, title, forced, sdh)


class SrtText(unittest.TestCase):
    def test_round_trip_keeps_text_exactly(self):
        blocks = [Block(1.5, 3.25, "\u202bأهلاً <i>بك</i>\u202c\n- سطر ثاني "), Block(3725.007, 3726.0, ".نعم")]
        self.assertEqual(parse_srt(format_srt(blocks)), blocks)

    def test_blank_line_inside_text_does_not_split_block(self):
        text = "1\n00:00:01,000 --> 00:00:02,000\nأول\n\nتكملة\n\n2\n00:00:03,000 --> 00:00:04,000\nثاني\n"
        self.assertEqual([b.text for b in parse_srt(text)], ["أول\n\nتكملة", "ثاني"])

    def test_number_only_line_of_dialogue_is_kept(self):
        text = "1\n00:00:01,000 --> 00:00:02,000\n2041\n\n2\n00:00:03,000 --> 00:00:04,000\nثاني\n"
        self.assertEqual([b.text for b in parse_srt(text)], ["2041", "ثاني"])

    def test_crlf_and_dot_milliseconds(self):
        self.assertEqual(parse_srt("1\r\n00:00:01.500 --> 00:00:02.000\r\nنص\r\n"), [Block(1.5, 2.0, "نص")])

    def test_arabic_encodings(self):
        text = format_srt([Block(1, 2, "مرحبا بك")])
        with tempfile.TemporaryDirectory() as d:
            for encoding in ("utf-8", "utf-8-sig", "utf-16", "cp1256"):
                path = Path(d) / f"{encoding}.srt"
                path.write_bytes(text.encode(encoding))
                self.assertEqual(read_srt(path), [Block(1, 2, "مرحبا بك")], encoding)

    def test_write_leaves_no_temp_file(self):
        with tempfile.TemporaryDirectory() as d:
            write_srt(Path(d) / "a.srt", [Block(1, 2, "نص")])
            self.assertEqual([p.name for p in Path(d).iterdir()], ["a.srt"])

    def test_persian_is_not_arabic(self):
        self.assertTrue(is_arabic([Block(1, 2, "أين كنت يا صديقي؟"), Block(3, 4, "شاهدت فيلم گودزيلا OK")]))
        self.assertFalse(is_arabic([Block(1, 2, "چیزی که می‌خواهی اینجاست"), Block(3, 4, "من نمی‌دانم کجا")]))
        self.assertFalse(is_arabic([Block(1, 2, "English only")]))
        self.assertFalse(is_arabic([]))

    def test_sound_only(self):
        for text in ("(GUNSHOT)", "[door slams]", "(SIGHS)\n(DOOR OPENS)", "♪♪"):
            self.assertTrue(is_sound_only(text), text)
        for text in ("(SIGHS) Come on.", "Hello", "MAN: Stop!", ""):
            self.assertFalse(is_sound_only(text), text)


class Finding(unittest.TestCase):
    def test_external_subs_belong_to_this_video_only(self):
        with tempfile.TemporaryDirectory() as d:
            folder = Path(d)
            mine = ["Film's [x].srt", "Film's [x].ar.srt", "Film's [x].ara.hi.srt"]
            for name in mine + ["Film's [x].Part2.srt", "Film's [x].en.srt", "Film's [x].fixed.ar.srt",
                                "._Film's [x].ar.srt", "Film's [x].ar.forced.srt", "Film's [x].mkv"]:
                (folder / name).touch()
            self.assertEqual([p.name for p in find_external_subs(folder / "Film's [x].mkv")], sorted(mine))

    def test_reference_priority(self):
        pgs, sdh, full = track(2, "hdmv_pgs_subtitle"), track(3, title="SDH", sdh=True), track(4)
        forced = track(1, title="Forced", forced=True)
        self.assertEqual(pick_reference([forced, pgs, sdh, full]), full)
        self.assertEqual(pick_reference([forced, pgs, sdh]), sdh)
        self.assertEqual(pick_reference([forced, pgs]), pgs)
        self.assertIsNone(pick_reference([forced, track(5, language="ara")]))

    def test_arabic_tracks_skip_forced_images_and_our_own(self):
        good = track(1, language="ara")
        tracks = [good, track(2, language="ara", forced=True), track(3, "hdmv_pgs_subtitle", "ara"),
                  track(4, language="ara", title="Arabic (SRT Fixing)"), track(5)]
        self.assertEqual(arabic_tracks(tracks), [good])


if __name__ == "__main__":
    unittest.main()
