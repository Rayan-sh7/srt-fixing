import unittest
from unittest.mock import patch

from srt_fixing import pipeline
from srt_fixing.models import Block, Note
from srt_fixing.pipeline import repair_timing
from srt_fixing.timing import is_healthy, offset_of

from .synthetic import episode, retime
from .test_reference import speech_for


def right_share(result, truth, reference):
    """Right = near its true time, or exactly on the English block it belongs to (line numbers tell which)."""
    partner = {b.text.split()[1]: b.start for b in reference}
    right = [abs(b.start - t.start) <= 0.5 or abs(b.start - partner[b.text.split()[1]]) <= 0.1
             for b, t in zip(result, truth, strict=True)]
    return sum(right) / len(right)


class RepairTiming(unittest.TestCase):
    def test_healthy_with_small_constant_offset_is_untouched(self):
        reference, truth = episode(40)
        slightly_late = retime(truth, lambda t: t + 0.4)
        repair = repair_timing(reference, slightly_late, 5000)
        self.assertEqual((repair.status, repair.blocks), ("healthy", slightly_late))

    def test_stretched_and_jumping_track_is_fixed(self):
        reference, truth = episode(41)
        repair = repair_timing(reference, retime(truth, lambda t: (t if t < 1500 else t + 12) / 0.959), 5000)
        self.assertEqual(repair.status, "fixed", repair.reasons)
        self.assertGreaterEqual(right_share(repair.blocks, truth, reference), 0.95)

    def test_wrong_episode_goes_to_review_untouched(self):
        other = episode(43)[1]
        repair = repair_timing(episode(42)[0], other, 5000)
        self.assertEqual((repair.status, repair.blocks), ("review", other))
        self.assertTrue(repair.reasons)

    def test_empty_inputs_go_to_review(self):
        reference, truth = episode(44, count=60)
        self.assertEqual(repair_timing(reference, [], 5000).status, "review")
        self.assertEqual(repair_timing([], truth, 5000).status, "review")


class SmallFixes(unittest.TestCase):
    def test_healthy_track_with_overlaps_keeps_every_start(self):
        reference, truth = episode(56)
        i = next(i for i in range(100, 200) if 0.01 < truth[i + 1].start - truth[i].end < 0.3)
        overlapping = list(truth)
        overlapping[i] = Block(truth[i].start, truth[i + 1].start + 0.4, truth[i].text)
        expected = repair_timing(reference, overlapping, 5000)
        self.assertEqual((expected.status, expected.retimed), ("fixed", False))
        self.assertEqual([b.start for b in expected.blocks], [b.start for b in truth])
        self.assertGreaterEqual(expected.overlaps, 1)

    def test_missing_opening_is_reported(self):
        reference, truth = episode(57)
        repair = repair_timing(reference, [b for b in truth if b.start > 90], 5000)
        self.assertEqual(len(repair.missing), 1)
        self.assertLess(repair.missing[0][0], 30)
        self.assertAlmostEqual(repair.missing[0][1], 90, delta=10)


class Credits(unittest.TestCase):
    def setUp(self):
        self.reference, self.truth = episode(55)
        gap = max(range(1, len(self.truth)), key=lambda i: self.truth[i].start - self.truth[i - 1].end)
        middle = (self.truth[gap - 1].end + self.truth[gap].start) / 2
        self.credit = Block(middle - 1, middle + 1, "ترجمة\nفلان الفلاني")
        self.arabic = self.truth[:gap] + [self.credit] + self.truth[gap:]

    def test_healthy_track_only_loses_the_credit(self):
        repair = repair_timing(self.reference, self.arabic, 5000)
        self.assertEqual((repair.status, repair.retimed), ("fixed", False))
        self.assertEqual((repair.blocks, repair.removed), (self.truth, [self.credit]))

    def test_damaged_track_loses_it_too(self):
        damaged = retime(self.arabic, lambda t: t / 0.959 + 12)
        repair = repair_timing(self.reference, damaged, 5000)
        self.assertEqual((repair.status, repair.retimed), ("fixed", True), repair.reasons)
        self.assertEqual([b.text for b in repair.removed], [self.credit.text])
        self.assertEqual([b.text for b in repair.blocks], [b.text for b in self.truth])
        self.assertTrue(all(0 <= i < len(repair.blocks) for i in repair.uncertain))

    def test_same_words_over_english_speech_stay(self):
        i = next(i for i, (a, r) in enumerate(zip(self.truth, self.reference)) if abs(a.start - r.start) < 0.05)
        spoken = [Block(b.start, b.end, "ترجمة فلان") if k == i else b for k, b in enumerate(self.truth)]
        self.assertEqual(repair_timing(self.reference, spoken, 5000).status, "healthy")


class WithAudio(unittest.TestCase):
    def setUp(self):
        self.reference, self.truth = episode(50)
        self.speech = speech_for(self.reference)

    def test_wrong_reference_never_moves_good_arabic(self):
        early = retime(self.reference, lambda t: t + 12)
        repair = repair_timing(early, self.truth, 5000, self.speech)
        self.assertEqual((repair.status, repair.blocks), ("healthy", self.truth))
        self.assertAlmostEqual(repair.reference_shift, -12, delta=0.3)

    def test_both_wrong_are_fixed_to_the_audio(self):
        late, damaged = retime(self.reference, lambda t: t + 7), retime(self.truth, lambda t: t / 0.959)
        repair = repair_timing(late, damaged, 5000, self.speech)
        self.assertEqual(repair.status, "fixed", repair.reasons)
        self.assertGreaterEqual(right_share(repair.blocks, self.truth, self.reference), 0.95)

    def test_reference_that_does_not_fit_the_audio_goes_to_review(self):
        other, arabic = episode(51)
        repair = repair_timing(other, arabic, 5000, self.speech)
        self.assertEqual(repair.status, "review")
        self.assertEqual(repair.blocks, arabic)

    def test_arabic_on_the_speech_needs_no_english(self):
        other = episode(51)[0]
        for reference in (other, []):
            repair = repair_timing(reference, self.truth, 5000, self.speech)
            self.assertEqual((repair.status, repair.by_audio, repair.blocks), ("healthy", True, self.truth))

    def test_poor_english_never_moves_good_arabic_but_still_finds_credits(self):
        drifting = retime(self.reference, lambda t: t * 1.002)
        gap = max(range(1, len(self.truth)), key=lambda i: self.truth[i].start - self.truth[i - 1].end)
        middle = (self.truth[gap - 1].end + self.truth[gap].start) / 2
        credit = Block(middle - 1, middle + 1, "ترجمة\nفلان الفلاني")
        repair = repair_timing(drifting, self.truth[:gap] + [credit] + self.truth[gap:], 5000, self.speech)
        self.assertEqual((repair.status, repair.by_audio, repair.retimed), ("fixed", True, False), repair.reasons)
        self.assertEqual((repair.blocks, repair.removed), (self.truth, [credit]))

    def test_refused_result_is_offered_only_when_it_is_a_sound_file(self):
        damaged = retime(self.truth, lambda t: t + 30)
        with patch.object(pipeline, "problems", return_value=[Note("doubtful", "شك")]):
            repair = repair_timing(self.reference, damaged, 5000, self.speech)
            self.assertEqual((repair.status, repair.blocks), ("review", damaged))
            self.assertEqual([b.text for b in repair.proposal], [b.text for b in self.truth])
            self.assertIsNone(repair_timing(self.reference, damaged, 900, self.speech).proposal)

    def test_sound_descriptions_are_not_doubtful(self):
        damaged = retime(self.truth, lambda t: t + 30)
        doubtful = repair_timing(self.reference, damaged, 5000).uncertain[0]
        damaged[doubtful] = Block(damaged[doubtful].start, damaged[doubtful].end, "(انفجار)")
        self.assertNotIn(doubtful, repair_timing(self.reference, damaged, 5000).uncertain)

    def test_uncertain_blocks_are_listed(self):
        damaged = retime(self.truth, lambda t: t + 30)
        repair = repair_timing(self.reference, damaged, 5000, self.speech)
        self.assertEqual(repair.status, "fixed", repair.reasons)
        self.assertLess(len(repair.uncertain), len(damaged) / 2)


class Judging(unittest.TestCase):
    def test_few_lucky_windows_do_not_make_a_track_healthy(self):
        reference, truth = episode(45)
        for shift in (40, 77, -33):
            self.assertFalse(is_healthy(reference, retime(truth, lambda t: t + shift)), shift)

    def test_near_ties_are_read_as_no_offset(self):
        reference, truth = episode(46)
        part = truth[100:114]
        extra = [b for b in retime(part[:2], lambda t: t - 5)]  # two blocks matching elsewhere by luck
        self.assertLess(abs(offset_of(reference, sorted(part + extra, key=lambda b: b.start))), 0.3)


if __name__ == "__main__":
    unittest.main()
