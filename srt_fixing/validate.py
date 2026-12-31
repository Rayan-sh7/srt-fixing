"""The acceptance gate: a result is saved only if nothing here objects."""

import re

from .models import Block, Note
from .timing import is_healthy, offset_of, windows

MIN_DURATION = 0.7
WORSE_LIMIT = 0.3
EPSILON = 0.002  # rounding to milliseconds
BEYOND_LIMIT = 0.05  # share of lines that may lie after the end of the video
OVERLAP = 0.05   # shorter overlaps cannot be seen
_PLACED = re.compile(r"\{[^}]*\\(?:an\d|pos|move)")  # signs shown elsewhere on screen, over the speech on purpose


def _speech(blocks: list[Block]) -> list[int]:
    return [i for i, b in enumerate(blocks) if not _PLACED.search(b.text)]


def count_overlaps(blocks: list[Block]) -> int:
    speech = _speech(blocks)
    return sum(blocks[i].end - blocks[k].start > OVERLAP for i, k in zip(speech, speech[1:]))


def separate(blocks: list[Block]) -> list[Block]:
    """End each line when the next one begins. Starts stay, except for lines shown at the same moment."""
    result, speech = list(blocks), _speech(blocks)
    for i, k in zip(speech, speech[1:]):
        this, following = result[i], result[k]
        if following.start >= this.end:
            continue
        begin = following.start
        if begin - this.start < MIN_DURATION:
            # shown together: share the time instead of leaving one of them unreadable
            begin = max(begin, min(this.start + MIN_DURATION, (this.start + following.end) / 2))
            result[k] = Block(begin, following.end, following.text)
        result[i] = Block(this.start, min(this.end, begin), this.text)
    return result


def tidy(blocks: list[Block], duration: float) -> list[Block]:
    """Remove overlaps and lengthen very short blocks where there is room. Order never changes.
    Lines after the end of the video (a preview this copy lacks) are kept; they are never shown."""
    result, latest = [], 0.0
    for b in blocks:
        latest = max(latest, b.start)
        end = max(b.end, latest)
        result.append(Block(latest, end if latest >= duration else min(end, duration), b.text))
    result = separate(result)
    speech = _speech(result)
    limits = {i: result[k].start for i, k in zip(speech, speech[1:])}
    for i, b in enumerate(result):
        if b.end - b.start < MIN_DURATION:
            longer = min(b.start + MIN_DURATION, limits.get(i, duration if b.start < duration else float("inf")))
            result[i] = Block(b.start, max(b.end, longer), b.text)
    return result


def _worse(reference: list[Block], before: list[Block], after: list[Block]) -> bool:
    old, new = offset_of(reference, before), offset_of(reference, after)
    return None not in (old, new) and abs(new) > abs(old) + WORSE_LIMIT


def keep_better_sections(reference: list[Block], original: list[Block], result: list[Block]) -> list[Block]:
    """Where a section matched better before the repair, put its original times back."""
    mixed = list(result)
    for part in windows(result):
        if _worse(reference, original[part], result[part]):
            mixed[part] = original[part]
    return mixed


def _kept(original: list[Block], removed: list[Block]) -> list[Block]:
    left = list(removed)
    kept = []
    for block in original:
        if block in left:
            left.remove(block)
        else:
            kept.append(block)
    return kept


def count_beyond(blocks: list[Block], duration: float) -> int:
    return sum(b.start >= duration for b in blocks)


def faults(original: list[Block], result: list[Block], removed: list[Block], duration: float) -> list[Note]:
    """What makes `result` a broken file, whatever its timing. Nobody may accept these."""
    if not result:
        return [Note("the result is empty", "النتيجة فارغة")]
    found = []

    kept = _kept(original, removed)
    if [b.text for b in kept] != [b.text for b in result]:
        found.append(Note("the Arabic text changed or a line is missing", "النص العربي تغير أو فيه بلوك ناقص غير مسجل"))

    if (any(b.start < 0 or b.start < duration and b.end > duration + EPSILON for b in result)
            or count_beyond(result, duration) > BEYOND_LIMIT * len(result)):
        found.append(Note("times outside the video", "توقيت خارج مدة الفيديو"))
    if any(b.end <= b.start for b in result):
        found.append(Note("a line that is never shown", "بلوك مدته صفر أو سالبة"))
    speech = [result[i] for i in _speech(result)]
    if (any(b.start < a.start - EPSILON for a, b in zip(result, result[1:]))
            or any(b.start < a.end - EPSILON for a, b in zip(speech, speech[1:]))):
        found.append(Note("overlapping or unordered lines", "بلوكات متداخلة أو غير مرتبة"))
    return found


def problems(original: list[Block], result: list[Block], removed: list[Block],
             duration: float, reference: list[Block]) -> list[Note]:
    """Reasons to refuse `result`; an empty list means it is accepted."""
    found = faults(original, result, removed, duration)
    if not is_healthy(reference, result):
        found.append(Note("the timing does not match the reference", "التوقيت ما يطابق المرجع"))
    kept = _kept(original, removed)
    if len(kept) == len(result):
        for part in windows(result):
            if _worse(reference, kept[part], result[part]):
                second = f"{result[part][0].start:.0f}"
                found.append(Note(f"a section became worse at second {second}", f"مقطع صار أسوأ عند الثانية {second}"))
                break
    return found
