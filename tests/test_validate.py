import unittest
from dataclasses import replace

from srt_fixing.models import Block
from srt_fixing.validate import count_overlaps, keep_better_sections, problems, separate, tidy

from .synthetic import episode, retime


class Tidy(unittest.TestCase):
    def test_overlap_removed_and_texts_kept(self):
        out = tidy([Block(1, 4, "أ"), Block(3, 5, "ب")], 100)
        self.assertEqual(out, [Block(1, 3, "أ"), Block(3, 5, "ب")])

    def test_simultaneous_blocks_both_stay_readable(self):
        out = tidy([Block(1, 4, "أ"), Block(1, 4, "ب")], 100)
        self.assertEqual([b.text for b in out], ["أ", "ب"])
        self.assertTrue(all(b.end - b.start >= 0.69 for b in out))
        self.assertLessEqual(out[0].end, out[1].start)

    def test_short_block_grows_only_into_free_space(self):
        out = tidy([Block(1, 1.2, "أ"), Block(5, 5.1, "ب"), Block(5.4, 7, "ج")], 100)
        self.assertAlmostEqual(out[0].end, 1.7)
        self.assertAlmostEqual(out[1].end, 5.4)

    def test_stays_inside_the_video(self):
        out = tidy([Block(-0.4, 1, "أ"), Block(98, 103, "ب")], 100)
        self.assertEqual((out[0].start, out[1].end), (0, 100))

    def test_lines_after_the_end_are_kept_as_they_are(self):
        after = [Block(101, 103, "ب"), Block(104, 104, "ج")]
        out = tidy([Block(99, 100.5, "أ"), *after], 100)
        self.assertEqual(out[:2], [Block(99, 100, "أ"), after[0]])
        self.assertTrue(all(b.end > b.start for b in out))


class Separate(unittest.TestCase):
    def test_line_ends_when_the_next_begins(self):
        blocks = [Block(1, 4.1, "أ"), Block(4, 6, "ب"), Block(7, 8, "ج")]
        self.assertEqual(count_overlaps(blocks), 1)
        self.assertEqual(separate(blocks), [Block(1, 4, "أ"), Block(4, 6, "ب"), Block(7, 8, "ج")])

    def test_signs_placed_elsewhere_on_screen_may_overlap(self):
        blocks = [Block(1, 5, "كلام"), Block(2, 4, "{\\an8}لافتة"), Block(4.8, 6, "كلام ثاني")]
        self.assertEqual(count_overlaps(blocks), 1)
        self.assertEqual(separate(blocks), [Block(1, 4.8, "كلام"), blocks[1], blocks[2]])
        self.assertEqual(tidy(blocks, 100), [Block(1, 4.8, "كلام"), blocks[1], blocks[2]])

    def test_clean_track_is_returned_as_is(self):
        blocks = [Block(1, 2, "أ"), Block(2, 2.3, "ب")]
        self.assertEqual((count_overlaps(blocks), separate(blocks)), (0, blocks))


class KeepBetterSections(unittest.TestCase):
    def test_only_the_section_that_got_worse_goes_back(self):
        reference, truth = episode(31)
        original = retime(truth, lambda t: t + 4 if t < 1500 else t)
        result = [replace(b, start=b.start + 0.6, end=b.end + 0.6) if b.start > 1700 else b for b in truth]
        kept = keep_better_sections(reference, original, result)
        self.assertEqual([b.text for b in kept], [b.text for b in truth])
        wrong = [k.text for k, t in zip(kept, truth) if abs(k.start - t.start) > 0.01]
        self.assertLess(len(wrong), 0.05 * len(truth))

    def test_good_result_is_returned_as_is(self):
        reference, truth = episode(32)
        self.assertEqual(keep_better_sections(reference, retime(truth, lambda t: t + 9), truth), truth)


class Gate(unittest.TestCase):
    def setUp(self):
        self.ref, truth = episode(30)
        self.good = tidy(truth, 5000)
        self.bad = retime(self.good, lambda t: t + 30)

    def judge(self, result, removed=(), original=None, duration=5000):
        return problems(original or self.bad, result, list(removed), duration, self.ref)

    def test_good_result_accepted(self):
        self.assertEqual(self.judge(self.good), [])

    def test_recorded_removal_accepted_unrecorded_rejected(self):
        shorter = self.good[:5] + self.good[6:]
        self.assertEqual(self.judge(shorter, [self.bad[5]]), [])
        self.assertTrue(self.judge(shorter))

    def test_one_changed_character_rejected(self):
        self.assertTrue(self.judge([replace(self.good[0], text=self.good[0].text + ".")] + self.good[1:]))

    def test_bad_times_rejected(self):
        first, second = self.good[0], self.good[1]
        for broken in (replace(first, start=-1), replace(first, end=second.start + 1), replace(first, end=first.start)):
            self.assertTrue(self.judge([broken] + self.good[1:]), broken)
        self.assertTrue(self.judge(self.good, duration=100))

    def test_result_that_does_not_match_reference_rejected(self):
        self.assertTrue(self.judge(self.bad))

    def test_one_worse_section_rejected(self):
        original = self.good
        worse = retime(self.good, lambda t: t if t < 1500 else t + 0.6)
        self.assertTrue(self.judge(worse, original=original))

    def test_a_few_lines_after_the_end_are_accepted_many_are_not(self):
        self.assertEqual(self.judge(self.good, duration=self.good[-6].start - 0.01), [])
        self.assertTrue(self.judge(self.good, duration=self.good[-60].start - 0.01))

    def test_empty_result_rejected(self):
        self.assertTrue(self.judge([]))


if __name__ == "__main__":
    unittest.main()
