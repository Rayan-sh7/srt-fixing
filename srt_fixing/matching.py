"""Pairing Arabic blocks with English ones, after timing has been roughly corrected.

Dynamic programming over the whole episode: the cheapest way to walk through both tracks in
order, taking groups of blocks at each step. One bad pair cannot push the rest out of place.
"""

from dataclasses import dataclass

from .models import Block
from .tracks import is_lyric

# (arabic blocks, reference blocks): cost of using this shape at all
SHAPES = {(1, 1): 0.0, (1, 2): 1.0, (2, 1): 1.0, (2, 2): 2.0, (1, 3): 2.0, (3, 1): 2.0}
SKIP_COST = 2.5
START_WEIGHT = 1.5      # per second of difference
END_WEIGHT = 0.7        # translators end blocks more freely than they start them
GAP_WEIGHT = 1.0        # per second of silence inside a group
LENGTH_WEIGHT = 0.8     # per doubling or halving of the expected text length
MAX_START_DIFF = 2.5    # farther apart than this is never a pair
STRONG_START = 0.8
STRONG_COST = 2.5
# English starts are copied only this close. On 403 pairs farther apart the corrected Arabic start
# was nearer to real speech more often than the English one, so there the translator's choice stays.
COPY_LIMIT = 0.5
# an untranslated stretch is worth telling about from this size
NEAR = 1.0
MISSING_BLOCKS = 3
MISSING_SECONDS = 8.0


@dataclass(frozen=True)
class Match:
    arabic: slice
    reference: slice
    strong: bool        # sure that these blocks say the same thing


def _length_ratio(reference: list[Block], arabic: list[Block]) -> float:
    """Arabic letters per English letter over the whole episode; 0 when a side has no text."""
    english, arab = (sum(len(b.text) for b in side) for side in (reference, arabic))
    return arab / english if english and arab else 0.0


def _group_cost(ara: list[Block], ref: list[Block], ratio: float) -> float:
    start = abs(ara[0].start - ref[0].start)
    if start > MAX_START_DIFF:
        return float("inf")
    cost = START_WEIGHT * start + END_WEIGHT * min(abs(ara[-1].end - ref[-1].end), MAX_START_DIFF)
    for side in (ara, ref):
        cost += GAP_WEIGHT * sum(max(0.0, b.start - a.end) for a, b in zip(side, side[1:]))
    if ratio:
        expected, actual = sum(len(b.text) for b in ref) * ratio + 5, sum(len(b.text) for b in ara) + 5
        factor = max(expected, actual) / min(expected, actual)  # +5 calms very short lines
        cost += LENGTH_WEIGHT * min(factor - 1, 3)
    return cost


def match_blocks(reference: list[Block], arabic: list[Block]) -> list[Match]:
    """Every block of both tracks appears in exactly one Match, in order."""
    rows, columns = len(arabic), len(reference)
    ratio = _length_ratio(reference, arabic)
    best = [[float("inf")] * (columns + 1) for _ in range(rows + 1)]
    step: list[list[tuple[int, int, float]]] = [[(0, 0, 0.0)] * (columns + 1) for _ in range(rows + 1)]
    best[0][0] = 0.0
    for i in range(rows + 1):
        row = best[i]
        for j in range(columns + 1):
            here = row[j]
            if here == float("inf"):
                continue
            if i < rows and here + SKIP_COST < best[i + 1][j]:
                best[i + 1][j], step[i + 1][j] = here + SKIP_COST, (1, 0, 0.0)
            if j < columns and here + SKIP_COST < row[j + 1]:
                row[j + 1], step[i][j + 1] = here + SKIP_COST, (0, 1, 0.0)
            if i == rows or j == columns or abs(arabic[i].start - reference[j].start) > MAX_START_DIFF:
                continue
            for (a, r), shape in SHAPES.items():
                if i + a <= rows and j + r <= columns:
                    cost = _group_cost(arabic[i:i + a], reference[j:j + r], ratio)
                    if here + cost + shape < best[i + a][j + r]:
                        best[i + a][j + r], step[i + a][j + r] = here + cost + shape, (a, r, cost)

    matches, i, j = [], rows, columns
    while i or j:
        a, r, cost = step[i][j]
        strong = bool(a and r) and cost <= STRONG_COST and abs(arabic[i - a].start - reference[j - r].start) <= STRONG_START
        matches.append(Match(slice(i - a, i), slice(j - r, j), strong))
        i, j = i - a, j - r
    return matches[::-1]


def missing_parts(reference: list[Block], arabic: list[Block]) -> list[tuple[float, float]]:
    """Stretches of English speech with no Arabic line anywhere near. Songs are left untranslated on purpose."""
    found, run = [], []
    for b in [*(b for b in reference if not is_lyric(b.text)), None]:
        if b and not any(a.start < b.end + NEAR and a.end > b.start - NEAR for a in arabic):
            run.append(b)
            continue
        if len(run) >= MISSING_BLOCKS and run[-1].end - run[0].start >= MISSING_SECONDS:
            found.append((run[0].start, run[-1].end))
        run = []
    return found


def final_times(reference: list[Block], arabic: list[Block], matches: list[Match]) -> tuple[list[Block], list[int]]:
    """The timing table of the design. Also returns the indexes of blocks nobody vouches for."""
    result, uncertain = list(arabic), []
    for m in matches:
        group = arabic[m.arabic]
        if not group:
            continue
        if not m.strong:
            uncertain += range(m.arabic.start, m.arabic.stop)
            continue
        begin, end = reference[m.reference.start].start, reference[m.reference.stop - 1].end
        first, length = group[0].start, group[-1].end - group[0].start
        if abs(first - begin) > COPY_LIMIT or length <= 0 or end <= begin:
            continue
        stretch = (end - begin) / length  # whole group onto the English span, inner gaps in proportion
        for index, b in zip(range(m.arabic.start, m.arabic.stop), group):
            result[index] = Block(begin + (b.start - first) * stretch, begin + (b.end - first) * stretch, b.text)
    return result, uncertain
