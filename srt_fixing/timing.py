"""Timing maths. Pure functions: no files, no processes, no language understanding.

Everything rests on one observation: when two tracks belong to the same episode, a large
share of their blocks start together once the right correction is applied, while wrong
corrections only match by chance. How much chance gives depends on how dense the two tracks are,
so each track is compared with itself played backwards: same density, no real relation.
"""

import numpy as np

from .models import Block, Fit

# Global equation
SPEEDS = np.arange(1760, 2241) / 2000  # 0.88-1.12, step 0.0005
MAX_OFFSET = 250.0
BIN = 0.1
VOTE_BINS = 7           # +-0.35 s around the centre bin
IDENTITY_MARGIN = 0.03  # "no change" wins unless something else matches this much better
MIN_BLOCKS = 30         # shorter tracks match too easily by chance, so their score is scaled down

# Match above chance. On 598 wrong pairs the highest was 0.06; on real and damaged tracks the lowest was 0.28.
SAME_EPISODE = 0.20
WRONG_EPISODE = 0.10

# Local correction
MAX_SHIFT = 60.0
SHIFT_STEP = 0.1
RASTER = 0.02
MATCH_SIGMA = 0.15
END_WEIGHT = 0.5    # ends agree less often than starts
DRIFT_COST = 10.0   # per second of gradual change between neighbouring blocks
JUMP_COST = 8.0     # flat price of a jump of any size
JUMP_SIZE = 0.5     # a larger change between neighbours is a jump and is not smoothed over
SMOOTH_BLOCKS = 21
MATCH_LIMIT = 0.25

# Judging
WINDOW = 180.0
WINDOW_STEP = 60.0
WINDOW_REACH = 10.0
WINDOW_MIN_BLOCKS = 12
WINDOW_MIN_VOTES = 0.35  # share of a window's blocks that must agree on an offset
HEALTHY_MEDIAN = 0.5
HEALTHY_WORST = 1.0
MIN_EVIDENCE = 0.6     # share of windows that must have a clear offset
TIE_MARGIN = 0.05      # offsets within one vote plus this share are a tie; the smallest one wins


def _starts(blocks: list[Block]) -> np.ndarray:
    return np.array([b.start for b in blocks], dtype=float)


# ── Global equation ───────────────────────────────────────────────────────────
def _votes(reference: np.ndarray, arabic: np.ndarray, reach: float) -> tuple[np.ndarray, np.ndarray]:
    """Differences reference - arabic, and how many fall around each bin of offsets."""
    diffs = (reference[None, :] - arabic[:, None]).ravel()
    diffs = diffs[np.abs(diffs) <= reach]
    bins = round(2 * reach / BIN) + 1
    index = np.rint((diffs + reach) / BIN).astype(int)
    counts = np.bincount(index, minlength=bins)
    return diffs, np.convolve(counts, np.ones(VOTE_BINS, dtype=int), "same")


def fit_global(reference: list[Block], arabic: list[Block]) -> Fit:
    if not reference or not arabic:
        return Fit(1.0, 0.0, 0.0)
    ref, ara = _starts(reference), _starts(arabic)
    weight = min(1.0, len(ara) / MIN_BLOCKS) / len(ara)

    # pairs too far apart to meet at any speed are dropped once, before the loop
    r, a = np.broadcast_to(ref, (len(ara), len(ref))).ravel(), np.repeat(ara, len(ref))
    near = np.abs(r - a) <= MAX_OFFSET + a * (SPEEDS[-1] - 1)
    r, a, bins = r[near] + MAX_OFFSET, a[near], round(2 * MAX_OFFSET / BIN) + 1

    best_votes, best_speed, best_bin = -1, 1.0, 0
    for speed in SPEEDS:
        index = np.rint((r - a * speed) / BIN).astype(np.int32)
        counts = np.bincount(index[(index >= 0) & (index < bins)], minlength=bins)
        votes = np.convolve(counts, np.ones(VOTE_BINS, dtype=int), "same")
        top = int(votes.argmax())
        if votes[top] > best_votes:
            best_votes, best_speed, best_bin = int(votes[top]), float(speed), top

    unchanged = int(_votes(ref, ara, MAX_OFFSET)[1][round(MAX_OFFSET / BIN)])
    if unchanged >= best_votes - IDENTITY_MARGIN * len(ara):
        return Fit(1.0, 0.0, unchanged * weight)

    centre = best_bin * BIN - MAX_OFFSET
    diffs = _votes(ref, ara * best_speed, MAX_OFFSET)[0]
    offset = float(diffs[np.abs(diffs - centre) <= BIN * VOTE_BINS / 2].mean())
    return Fit(best_speed, offset, best_votes * weight)


def verdict(above_chance: float) -> str:
    return "same" if above_chance >= SAME_EPISODE else "wrong" if above_chance < WRONG_EPISODE else "unsure"


def apply_fit(blocks: list[Block], fit: Fit) -> list[Block]:
    return [Block(b.start * fit.speed + fit.offset, b.end * fit.speed + fit.offset, b.text) for b in blocks]


# ── Local correction ──────────────────────────────────────────────────────────
def _raster(times: np.ndarray, length: int) -> np.ndarray:
    """1.0 at each time, fading over MATCH_SIGMA, sampled every RASTER seconds."""
    signal = np.zeros(length)
    reach = int(4 * MATCH_SIGMA / RASTER)
    steps = np.arange(-reach, reach + 1)
    for t in times:
        at = round(t / RASTER) + steps
        inside = (at >= 0) & (at < length)
        signal[at[inside]] = np.maximum(signal[at[inside]], np.exp(-((at[inside] * RASTER - t) / MATCH_SIGMA) ** 2 / 2))
    return signal


def _cheapest_move(score: np.ndarray, slope: np.ndarray, room: int) -> tuple[np.ndarray, np.ndarray]:
    """For every shift: the best previous shift, by drifting there or by jumping, and its score.
    A jump may go back by at most `room` steps, the gap to the previous block, so order is kept."""
    index = np.arange(len(score))

    def climb(values):  # running best and where it came from
        best = np.maximum.accumulate(values)
        fresh = np.concatenate(([True], values[1:] > best[:-1]))
        return best, np.maximum.accumulate(np.where(fresh, index, 0))

    up, up_from = climb(score + slope)
    down, down_from = climb((score - slope)[::-1])
    up, down, down_from = up - slope, down[::-1] + slope, len(score) - 1 - down_from[::-1]
    best, source = np.where(up >= down, up, down), np.where(up >= down, up_from, down_from)
    highest, highest_from = climb(score)
    reachable = np.minimum(index + room, len(score) - 1)
    jump = highest[reachable] - JUMP_COST
    return np.maximum(jump, best), np.where(jump > best, highest_from[reachable], source)


def _smooth(shifts: np.ndarray) -> np.ndarray:
    """Average out the 0.1 s steps, separately on each side of every jump."""
    result = []
    for part in np.split(shifts, np.flatnonzero(np.abs(np.diff(shifts)) > JUMP_SIZE) + 1):
        width = min(SMOOTH_BLOCKS, len(part)) // 2
        result += [part[max(0, i - width):i + width + 1].mean() for i in range(len(part))]
    return np.array(result)


def correct_local(reference: list[Block], blocks: list[Block]) -> list[Block]:
    """Give each block its own shift: the cheapest path that lands blocks on the reference
    while changing the shift as little as possible (Viterbi over a grid of shifts)."""
    if not reference or not blocks:
        return list(blocks)
    shifts = np.arange(-round(MAX_SHIFT / SHIFT_STEP), round(MAX_SHIFT / SHIFT_STEP) + 1) * SHIFT_STEP
    length = int((max(reference[-1].end, blocks[-1].end) + MAX_SHIFT + 5) / RASTER)
    start_signal = _raster(_starts(reference), length)
    end_signal = _raster(np.array([b.end for b in reference]), length)

    def reward(signal, time):
        at = np.rint((time + shifts) / RASTER).astype(int)
        return np.where((at >= 0) & (at < length), signal[np.clip(at, 0, length - 1)], 0)

    slope = np.arange(len(shifts)) * DRIFT_COST * SHIFT_STEP
    score, sources = np.zeros(len(shifts)), []
    for i, b in enumerate(blocks):
        if i:
            room = max(0, int((b.start - blocks[i - 1].start) / SHIFT_STEP))
            score, source = _cheapest_move(score, slope, room)
            sources.append(source)
        score = score + reward(start_signal, b.start) + END_WEIGHT * reward(end_signal, b.end)

    path = [int(score.argmax())]
    for source in reversed(sources):
        path.append(int(source[path[-1]]))
    chosen = _smooth(shifts[path[::-1]])
    return [Block(b.start + float(s), b.end + float(s), b.text) for b, s in zip(blocks, chosen)]


def matched_share(reference: list[Block], blocks: list[Block]) -> float:
    """Share of blocks that start together with a reference block, scaled down for tiny tracks."""
    if not reference or not blocks:
        return 0.0
    ref, ara = np.sort(_starts(reference)), _starts(blocks)
    after = np.clip(np.searchsorted(ref, ara), 1, len(ref) - 1) if len(ref) > 1 else np.zeros(len(ara), int)
    nearest = np.minimum(np.abs(ref[after] - ara), np.abs(ref[after - 1] - ara))
    return float((nearest <= MATCH_LIMIT).mean()) * min(1.0, len(ara) / MIN_BLOCKS)


def align(reference: list[Block], arabic: list[Block]) -> tuple[Fit, list[Block], float]:
    """Global equation, then local correction, then the share of blocks that match."""
    fit = fit_global(reference, arabic)
    corrected = correct_local(reference, apply_fit(arabic, fit))
    return fit, corrected, matched_share(reference, corrected)


def chance_level(reference: list[Block], arabic: list[Block]) -> float:
    """What this track would match by luck: the same work on a copy played backwards."""
    if not arabic:
        return 0.0
    end = max(b.end for b in arabic)
    return align(reference, [Block(end - b.end, end - b.start, b.text) for b in reversed(arabic)])[2]


# ── Judging ───────────────────────────────────────────────────────────────────
def windows(blocks: list[Block]) -> list[slice]:
    """Overlapping three-minute groups of blocks, one per minute, skipping nearly empty ones."""
    if not blocks:
        return []
    starts = _starts(blocks)
    groups = [slice(int(np.searchsorted(starts, begin)), int(np.searchsorted(starts, begin + WINDOW)))
              for begin in np.arange(0, starts[-1], WINDOW_STEP)]
    return [g for g in groups if g.stop - g.start >= WINDOW_MIN_BLOCKS]


def offset_of(reference: list[Block], blocks: list[Block]) -> float | None:
    """Remaining offset of a group of blocks, or None when the evidence is too weak."""
    if not reference or not blocks:
        return None
    votes = _votes(_starts(reference), _starts(blocks), WINDOW_REACH)[1]
    offsets = np.arange(len(votes)) * BIN - WINDOW_REACH
    top = np.flatnonzero(votes >= votes.max() - 1 - TIE_MARGIN * len(blocks))
    best = top[np.abs(offsets[top]).argmin()]
    return round(float(offsets[best]), 1) if votes[best] >= WINDOW_MIN_VOTES * len(blocks) else None


def window_offsets(reference: list[Block], blocks: list[Block]) -> list[tuple[float, float]]:
    """(time of first block, remaining offset) for every window with enough evidence."""
    found = [(blocks[w.start].start, offset_of(reference, blocks[w])) for w in windows(blocks)]
    return [(begin, offset) for begin, offset in found if offset is not None]


def is_healthy(reference: list[Block], blocks: list[Block]) -> bool:
    offsets = [abs(offset) for _, offset in window_offsets(reference, blocks)]
    if not offsets or len(offsets) < MIN_EVIDENCE * len(windows(blocks)):
        return False
    return float(np.median(offsets)) < HEALTHY_MEDIAN and max(offsets) <= HEALTHY_WORST
