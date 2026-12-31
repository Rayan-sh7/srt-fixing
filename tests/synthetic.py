"""Invented episodes with a known right answer. No real subtitle text."""

import random

from srt_fixing.models import Block


def episode(seed: int, count: int = 550, shared: float = 0.55) -> tuple[list[Block], list[Block]]:
    """(reference, arabic) with correct timing; only `shared` of the starts coincide, as in real files."""
    rnd = random.Random(seed)
    reference, arabic, clock = [], [], 20.0
    for i in range(count):
        length = rnd.uniform(1.0, 4.5)
        reference.append(Block(clock, clock + length, f"line {i}"))
        shift = rnd.gauss(0, 0.08) if rnd.random() < shared else rnd.choice((-1, 1)) * rnd.uniform(0.5, 1.4)
        arabic.append(Block(clock + shift, clock + shift + length * 0.95, f"سطر {i}"))
        clock += length + (rnd.uniform(0.05, 1.5) if rnd.random() < 0.8 else rnd.uniform(3, 25))
    arabic.sort(key=lambda b: b.start)
    # like real tracks, a line is gone when the next one comes
    arabic = [Block(b.start, min(b.end, n.start), b.text) for b, n in zip(arabic, arabic[1:])] + arabic[-1:]
    return reference, arabic


def retime(blocks: list[Block], change) -> list[Block]:
    return [Block(change(b.start), change(b.end), b.text) for b in blocks]


def share_within(result: list[Block], truth: list[Block], limit: float = 0.5) -> float:
    return sum(abs(r.start - t.start) <= limit for r, t in zip(result, truth, strict=True)) / len(truth)
