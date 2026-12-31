import random
import unittest

from srt_fixing.matching import Match, final_times, match_blocks, missing_parts
from srt_fixing.models import Block

from .synthetic import episode


def pairs(matches):
    return [(m.arabic.start, m.arabic.stop, m.reference.start, m.reference.stop) for m in matches]


class Matching(unittest.TestCase):
    def test_merges_and_splits_are_recovered(self):
        rnd = random.Random(1)
        reference, _ = episode(70, count=300)
        arabic, expected, i = [], [], 0
        while i < len(reference):
            b, kind = reference[i], rnd.random()
            if kind < 0.15 and i + 1 < len(reference) and reference[i + 1].start - b.end < 1:
                arabic.append(Block(b.start + rnd.gauss(0, 0.1), reference[i + 1].end + rnd.gauss(0, 0.1), "مدموج"))
                expected.append((len(arabic) - 1, len(arabic), i, i + 2))
                i += 2
                continue
            if kind > 0.85 and b.end - b.start > 2.5:
                middle = (b.start + b.end) / 2
                arabic += [Block(b.start, middle, "أول"), Block(middle, b.end, "ثاني")]
                expected.append((len(arabic) - 2, len(arabic), i, i + 1))
            else:
                arabic.append(Block(b.start + rnd.gauss(0, 0.1), b.end + rnd.gauss(0, 0.1), "نص"))
                expected.append((len(arabic) - 1, len(arabic), i, i + 1))
            i += 1
        found = pairs(match_blocks(reference, arabic))
        right = len(set(found) & set(expected)) / len(expected)
        self.assertGreaterEqual(right, 0.97)

    def test_every_block_appears_once_and_in_order(self):
        reference, arabic = episode(71)
        matches = match_blocks(reference, arabic)
        self.assertEqual([i for m in matches for i in range(m.arabic.start, m.arabic.stop)], list(range(len(arabic))))
        self.assertEqual([i for m in matches for i in range(m.reference.start, m.reference.stop)], list(range(len(reference))))

    def test_extra_block_is_left_unmatched(self):
        reference = [Block(10, 12, "Hello there"), Block(30, 32, "Goodbye now")]
        arabic = [Block(10, 12, "أهلاً بك"), Block(20, 23, "ترجمة فلان"), Block(30, 32, "وداعاً الآن")]
        self.assertIn(Match(slice(1, 2), slice(1, 1), False), match_blocks(reference, arabic))

    def test_empty(self):
        self.assertEqual(match_blocks([], []), [])
        self.assertEqual(pairs(match_blocks([], [Block(1, 2, "نص")])), [(0, 1, 0, 0)])


class MissingParts(unittest.TestCase):
    def test_untranslated_opening_is_found(self):
        reference = [Block(i * 4, i * 4 + 3, "line") for i in range(40)]
        arabic = [Block(b.start, b.end, "نص") for b in reference]
        self.assertEqual(missing_parts(reference, arabic), [])
        self.assertEqual(missing_parts(reference, arabic[10:]), [(0, 39)])
        self.assertEqual(missing_parts(reference, arabic[:20] + arabic[28:]), [(80, 111)])
        self.assertEqual(missing_parts(reference, arabic[:20] + arabic[22:]), [])  # two lines are not worth a warning

    def test_songs_are_not_missing_speech(self):
        reference = [Block(4 * i, 4 * i + 3, "♪ la la ♪" if i < 8 else "talk") for i in range(16)]
        self.assertEqual(missing_parts(reference, [Block(90, 91, "أ")]), [(32, 63)])
        self.assertEqual(missing_parts(reference[:9], [Block(90, 91, "أ")]), [])


class FinalTimes(unittest.TestCase):
    def times(self, reference, arabic, a, r, strong=True):
        blocks, uncertain = final_times(reference, arabic, [Match(slice(0, a), slice(0, r), strong)])
        self.assertEqual([b.text for b in blocks], [b.text for b in arabic])
        return [(round(b.start, 3), round(b.end, 3)) for b in blocks], uncertain

    def test_one_to_one_takes_reference_time(self):
        self.assertEqual(self.times([Block(5, 8, "x")], [Block(5.4, 7, "أ")], 1, 1), ([(5, 8)], []))

    def test_one_arabic_over_several(self):
        self.assertEqual(self.times([Block(5, 8, "x"), Block(9, 11, "y")], [Block(5, 10, "أ")], 1, 2), ([(5, 11)], []))

    def test_several_arabic_share_one_by_their_lengths(self):
        arabic = [Block(10.4, 11.4, "أ"), Block(11.4, 13.4, "ب"), Block(13.4, 14.4, "ج")]
        self.assertEqual(self.times([Block(10, 18, "x")], arabic, 3, 1), ([(10, 12), (12, 16), (16, 18)], []))

    def test_gaps_inside_a_shared_group_survive(self):
        arabic = [Block(10, 12, "أ"), Block(13, 14, "ب")]
        self.assertEqual(self.times([Block(10.2, 14.2, "x")], arabic, 2, 1), ([(10.2, 12.2), (13.2, 14.2)], []))

    def test_deliberate_difference_is_kept_but_not_uncertain(self):
        self.assertEqual(self.times([Block(5, 8, "x")], [Block(5.7, 8, "أ")], 1, 1), ([(5.7, 8)], []))

    def test_weak_or_unmatched_keeps_its_time(self):
        arabic = [Block(5.4, 7, "أ")]
        self.assertEqual(self.times([Block(5, 8, "x")], arabic, 1, 1, False), ([(5.4, 7)], [0]))
        self.assertEqual(self.times([], arabic, 1, 0, False), ([(5.4, 7)], [0]))


if __name__ == "__main__":
    unittest.main()
