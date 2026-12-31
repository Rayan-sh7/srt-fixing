import unittest

from srt_fixing.models import Block, Fit
from srt_fixing.timing import align, apply_fit, chance_level, correct_local, fit_global, is_healthy, verdict

from .synthetic import episode, retime, share_within


class GlobalFit(unittest.TestCase):
    def check(self, speed, offset):
        """Damage a good track so that (speed, offset) is the exact repair."""
        reference, truth = episode(1)
        fit = fit_global(reference, retime(truth, lambda t: (t - offset) / speed))
        self.assertAlmostEqual(fit.speed, speed, delta=0.0006)
        self.assertAlmostEqual(fit.offset, offset, delta=1.0)

    def test_offset(self): self.check(1.0, -57.0)
    def test_stretched(self): self.check(0.9145, 0.0)
    def test_25fps(self): self.check(0.959, 12.9)

    def test_healthy_track_is_left_exactly_alone(self):
        reference, truth = episode(2)
        fit = fit_global(reference, truth)
        self.assertEqual((fit.speed, fit.offset), (1.0, 0.0))

    def test_other_episode_stays_near_chance(self):
        for seed in range(10, 16):
            reference, other = episode(seed)[0], episode(seed + 100)[1]
            above = align(reference, other)[2] - chance_level(reference, other)
            self.assertEqual(verdict(above), "wrong", (seed, above))

    def test_right_episode_is_far_above_chance_even_with_jumps(self):
        reference, truth = episode(17)
        damaged = retime(truth, lambda t: t if t < 900 else t + 9 if t < 1700 else t + 31)
        self.assertEqual(verdict(align(reference, damaged)[2] - chance_level(reference, damaged)), "same")

    def test_empty_and_tiny_tracks_are_never_accepted(self):
        reference, truth = episode(3)
        for ref, ara in ((reference, []), ([], truth), (reference, truth[:8])):
            self.assertNotEqual(verdict(align(ref, ara)[2] - chance_level(ref, ara)), "same")

    def test_apply_keeps_text(self):
        self.assertEqual(apply_fit([Block(10, 12, "نص")], Fit(0.5, 3, 1)), [Block(8, 9, "نص")])


class LocalCorrection(unittest.TestCase):
    def check(self, change, minimum=0.95):
        reference, truth = episode(4)
        fixed = correct_local(reference, retime(truth, change))
        self.assertGreaterEqual(share_within(fixed, truth), minimum)
        self.assertEqual([b.text for b in fixed], [b.text for b in truth])

    def test_gradual_drift(self): self.check(lambda t: t - 5 * t / 2600)
    def test_two_jumps(self): self.check(lambda t: t if t < 800 else t - 8 if t < 1700 else t + 20)

    def test_missing_scene(self):
        reference, truth = episode(5)
        kept = [b for b in truth if not 900 <= b.start < 945]
        cut = retime(kept, lambda t: t if t < 900 else t - 45)
        self.assertGreaterEqual(share_within(correct_local(reference, cut), kept), 0.95)

    def test_healthy_blocks_barely_move(self):
        reference, truth = episode(6)
        moved = [abs(a.start - b.start) for a, b in zip(correct_local(reference, truth), truth)]
        self.assertLess(max(moved), 0.25)

    def test_is_healthy(self):
        reference, truth = episode(7)
        self.assertTrue(is_healthy(reference, truth))
        self.assertFalse(is_healthy(reference, retime(truth, lambda t: t + 2)))
        self.assertFalse(is_healthy(reference, retime(truth, lambda t: t if t < 1500 else t + 3)))


if __name__ == "__main__":
    unittest.main()
