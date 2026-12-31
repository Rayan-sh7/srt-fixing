"""Order of the steps for one Arabic track. No files are touched here."""

from dataclasses import dataclass, field

import numpy as np

from .cleanup import is_credit, without_counterpart
from .matching import Match, final_times, match_blocks, missing_parts
from .models import Block, Fit, Note, Quality
from .reference import check_audio
from .timing import align, chance_level, is_healthy, verdict
from .tracks import is_sound_only
from .validate import count_beyond, count_overlaps, faults, keep_better_sections, problems, separate, tidy

HEALTHY_SPEED = 0.002    # a larger speed error always needs fixing
REFERENCE_LIMIT = 0.5    # seconds the reference may be off before it is shifted
# Arabic that sits on the speech by itself. Wrong episodes reached a strength of 5.0; the 22 right tracks
# without any English had 10.9 or more, and good tracks beside a poor English one 12.2 or more.
DIRECT_STRENGTH = 8.0
DIRECT_OFFSET = 0.3


@dataclass
class Repair:
    status: str                   # "healthy", "fixed" or "review"
    blocks: list[Block]           # the corrected blocks; the untouched original unless "fixed"
    reasons: list[Note] = field(default_factory=list)
    fit: Fit = Fit(1.0, 0.0, 0.0)
    match: float = 0.0            # share of blocks that start with a reference block after correction
    chance: float = 0.0           # the same share for a track with no real relation
    reference_shift: float = 0.0  # what the audio said the reference needed
    uncertain: list[int] = field(default_factory=list)  # places in `blocks` with speech but no strong pair
    removed: list[Block] = field(default_factory=list)  # credits, with their original times
    retimed: bool = False         # False when only credits or overlaps were dealt with
    overlaps: int = 0             # lines that were still on screen when the next one came
    missing: list[tuple[float, float]] = field(default_factory=list)  # English speech without Arabic
    before: Quality | None = None
    after: Quality | None = None
    audio_offset: float | None = None  # where the audio places the final blocks; near 0 is good
    by_audio: bool = False        # the audio alone vouches for the timing, not the English track
    beyond: int = 0               # lines after the end of the video, which are never shown
    proposal: list[Block] | None = None  # for "review": a sound file the user may still choose


def _quality(reference: list[Block], blocks: list[Block], matches: list[Match]) -> Quality | None:
    gaps = [abs(blocks[m.arabic.start].start - reference[m.reference.start].start) for m in matches if m.strong]
    if not gaps:
        return None
    return Quality(float(np.median(gaps)), float(np.mean([gap <= 0.5 for gap in gaps])))


def _credits(arabic: list[Block], matches: list[Match]) -> set[int]:
    return {i for i in without_counterpart(matches) if is_credit(arabic[i].text)}


def _keep_timing(repair: Repair, reference: list[Block], arabic: list[Block]) -> Repair:
    """The timing is good: only credits and overlaps are dealt with."""
    matches = match_blocks(reference, arabic)
    repair.before = repair.after = _quality(reference, arabic, matches)
    repair.removed = [arabic[i] for i in sorted(_credits(arabic, matches))]
    repair.blocks = [b for b in arabic if b not in repair.removed]
    repair.overlaps = count_overlaps(repair.blocks)
    if repair.overlaps:
        repair.blocks = separate(repair.blocks)
    repair.status = "fixed" if repair.removed or repair.overlaps else "healthy"
    repair.missing = missing_parts(reference, repair.blocks)
    return repair


def _on_the_audio(reference: list[Block], arabic: list[Block], offset: float) -> Repair:
    """The Arabic is right, so the English is laid over it, only to find credits and gaps."""
    repair = Repair("healthy", arabic, audio_offset=offset, by_audio=True)
    reference = [b for b in reference if not is_sound_only(b.text)]
    if reference:
        placed, match = align(arabic, reference)[1:]
        repair.match = match - chance_level(arabic, reference)
        if verdict(repair.match) == "same":  # otherwise "no English counterpart" would prove nothing
            return _keep_timing(repair, placed, arabic)
    return repair


def repair_timing(reference: list[Block], arabic: list[Block], duration: float,
                  speech: np.ndarray | None = None) -> Repair:
    arabic = sorted(arabic, key=lambda b: b.start)
    repair = _against_reference(reference, arabic, duration, speech)
    if speech is None or (repair.status != "review" and not repair.retimed):
        return repair
    direct = check_audio(speech, arabic)
    if not (direct.clear and direct.steady) or direct.strength < DIRECT_STRENGTH or abs(direct.offset) > DIRECT_OFFSET:
        return repair
    if repair.status == "fixed" and check_audio(speech, repair.blocks).strength >= direct.strength:
        return repair  # good before, better now
    return _on_the_audio(reference, arabic, direct.offset)


def _against_reference(reference: list[Block], arabic: list[Block], duration: float,
                       speech: np.ndarray | None) -> Repair:
    repair = Repair("review", arabic)

    if speech is not None:
        audio = check_audio(speech, reference)
        if not audio.clear or not audio.steady:
            repair.reasons = [Note("the English subtitle does not match the audio", "الترجمة الإنجليزية ما تطابق الصوت")]
            return repair
        if abs(audio.offset) > REFERENCE_LIMIT:
            repair.reference_shift = audio.offset
            reference = [Block(b.start + audio.offset, b.end + audio.offset, b.text) for b in reference]
    reference = [b for b in reference if not is_sound_only(b.text)]

    repair.fit, corrected, repair.match = align(reference, arabic)
    repair.chance = chance_level(reference, arabic)
    same = verdict(repair.match - repair.chance)
    if same == "wrong":
        repair.reasons = [Note("the subtitle belongs to another video", "الترجمة لا تطابق هذه الحلقة")]
        return repair
    doubts = [Note("a weak match that needs confirming", "التطابق ضعيف ويحتاج تأكيد")] if same == "unsure" else []
    if not doubts and abs(repair.fit.speed - 1) <= HEALTHY_SPEED and is_healthy(reference, arabic):
        return _keep_timing(repair, reference, arabic)

    matches = match_blocks(reference, corrected)
    credits = _credits(arabic, matches)
    result, uncertain = final_times(reference, corrected, matches)
    result = tidy(keep_better_sections(reference, arabic, result), duration)
    repair.before, repair.after = _quality(reference, arabic, matches), _quality(reference, result, matches)
    kept = [i for i in range(len(result)) if i not in credits]
    result, removed = [result[i] for i in kept], [arabic[i] for i in sorted(credits)]
    repair.reasons = doubts + problems(arabic, result, removed, duration, reference)
    if speech is not None:
        after = check_audio(speech, result)
        repair.audio_offset = after.offset
        if not after.clear or abs(after.offset) > REFERENCE_LIMIT:
            repair.reasons.append(Note("the audio does not support the result", "الصوت ما يؤيد النتيجة"))
    if repair.reasons:
        if not faults(arabic, result, removed, duration):
            repair.proposal = result
    else:
        doubtful = set(uncertain)
        repair.beyond = count_beyond(result, duration)
        repair.overlaps, repair.missing = count_overlaps(arabic), missing_parts(reference, result)
        repair.status, repair.retimed, repair.blocks, repair.removed = "fixed", True, result, removed
        repair.uncertain = [place for place, i in enumerate(kept)
                            if i in doubtful and not is_sound_only(arabic[i].text)]
    return repair
