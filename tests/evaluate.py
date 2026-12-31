"""Measure the engine on real subtitles kept outside git.

    python -m tests.evaluate SAMPLES_DIR

SAMPLES_DIR holds NAME.ref.srt or NAME.ref.mkv (picture subtitles), NAME.ar.srt and EPISODE.wav.
Names look like EPISODE-TRACK. Text read from pictures and detected speech are kept there for later runs.
Healthy tracks are damaged in known ways, repaired, and
compared with their original times.
"""

import random
import sys
import time
from collections import defaultdict
from concurrent.futures import ProcessPoolExecutor
from pathlib import Path

import numpy as np

from srt_fixing.cleanup import plain
from srt_fixing.models import Block
from srt_fixing.pipeline import repair_timing
from srt_fixing.ocr import read_pgs
from srt_fixing.reference import detect_speech
from srt_fixing.timing import window_offsets
from srt_fixing.tracks import read_srt, write_srt

LIMIT = 0.5
CLEAN = 0.3   # only tracks this close to the reference everywhere can serve as the right answer
LONG = 1e5  # duration is not under test here


def load(folder: Path, name: str) -> tuple[list[Block], list[Block], np.ndarray]:
    srt = folder / f"{name}.ref.srt"
    if not srt.exists():
        write_srt(srt, read_pgs(folder / f"{name}.ref.mkv"))
    speech = folder / f"{name.split('-')[0]}.npy"
    if not speech.exists():
        np.save(speech, detect_speech(speech.with_suffix(".wav")))
    blocks = [sorted(read_srt(path), key=lambda b: b.start) for path in (srt, folder / f"{name}.ar.srt")]
    return *blocks, np.load(speech)


def damages(blocks: list[Block], seed: int):
    """Yield (kind, damaged blocks, true start of each)."""
    rnd, last = random.Random(seed), blocks[-1].end

    def warp(change, part=blocks):
        """A backward jump means a scene was cut, so blocks that would fall out of order are dropped."""
        out, truth = [], []
        for b in part:
            if not out or change(b.start) >= out[-1].start:
                out.append(Block(change(b.start), change(b.end), b.text))
                truth.append(b.start)
        return out, truth

    offset = rnd.choice((-1, 1)) * rnd.uniform(3, 150)
    speed = rnd.choice((0.915, 0.959, 0.9935, 1.001, 1.0427))
    first, second = last * rnd.uniform(0.2, 0.4), last * rnd.uniform(0.55, 0.8)
    x, y, gap = rnd.uniform(2, 25), -rnd.uniform(2, 25), rnd.uniform(15, 50)

    yield "offset", *warp(lambda t: t + offset)
    yield "stretch", *warp(lambda t: (t + 9) / speed)
    yield "jumps", *warp(lambda t: t if t < first else t + x if t < second else t + y)
    yield "drift", *warp(lambda t: t + 6 * t / last)
    yield "missing scene", *warp(lambda t: t if t < first else t - gap,
                                 [b for b in blocks if not first <= b.start < first + gap])
    yield "stretch+jump", *warp(lambda t: (t if t < second else t + x) / speed)

    changed, truth, i = [], [], 0
    while i < len(blocks):
        b = blocks[i]
        i += 1
        end = b.end
        if rnd.random() < 0.15 and i < len(blocks) and blocks[i].start - b.end < 1:
            end = blocks[i].end
            i += 1
        elif rnd.random() < 0.15 and b.end - b.start > 2.5:
            middle = (b.start + b.end) / 2
            changed.append(Block(b.start + offset, middle + offset, b.text))
            truth.append(b.start)
            b = Block(middle, b.end, b.text)
        changed.append(Block(b.start + offset, end + offset, b.text))
        truth.append(b.start)
    yield "merge/split", changed, truth


def original(job):
    name, ref, arabic, speech = job
    repair = repair_timing(ref, arabic, LONG, speech)
    offsets = [o for _, o in window_offsets(ref, arabic)]
    before, clean = offsets[::5], all(abs(o) <= CLEAN for o in offsets)
    after = [o for _, o in window_offsets(ref, repair.blocks)][::5] if repair.status == "fixed" else "-"
    rows = []
    if not repair.retimed and repair.status != "review":  # its own timing is good, so it can be the right answer
        arabic = repair.blocks
        for kind, damaged, truth in damages(arabic, len(arabic)):
            fixed = repair_timing(ref, damaged, LONG, speech)
            errors = [abs(b.start - t) for b, t in zip(fixed.blocks, truth, strict=True)]
            if fixed.removed:  # credits are gone already, so anything removed now is dialogue
                fixed.reasons = fixed.reasons + ["DIALOGUE REMOVED"]
            share = sum(e <= LIMIT for e in errors) / len(errors) if clean else None
            rows.append((kind, name, fixed.status, share, fixed.match - fixed.chance, fixed.reasons))
    return name, repair, len(arabic), before, after, rows


def swapped(job):
    one, other, ref, arabic, speech = job
    repair = repair_timing(ref, arabic, LONG, speech)
    return one, other, repair.status, repair.match - repair.chance


def main(folder: Path) -> None:
    began = time.time()
    names = sorted(p.name[:-len(".ar.srt")] for p in folder.glob("*.ar.srt"))
    data = {n: load(folder, n) for n in names}
    kinds = defaultdict(list)
    with ProcessPoolExecutor(8) as pool:
        print("== originals")
        for name, r, count, before, after, rows in pool.map(original, [(n, *data[n]) for n in names]):
            print(f"{name:10}{r.status:8}{count:5} blocks, match {r.match:.0%} chance {r.chance:.0%}, speed {r.fit.speed:.4f}, "
                  f"offset {r.fit.offset:+.1f}, reference {r.reference_shift:+.1f}, uncertain {len(r.uncertain)}, removed {[plain(b.text)[:40] for b in r.removed]} | windows before {before} after {after} {r.reasons or ''}", flush=True)
            for kind, *row in rows:
                kinds[kind].append(row)
        print("== damaged on purpose")
        for kind, rows in kinds.items():
            shares = [share for _, status, share, _, _ in rows if status == "fixed" and share is not None]
            print(f"{kind:14} fixed {sum(row[1] == 'fixed' for row in rows)}/{len(rows)}, lowest above chance {min(row[3] for row in rows):.0%}"
                  f" | within {LIMIT}s on {len(shares)} clean tracks: mean {sum(shares) / max(len(shares), 1):.1%}, worst {min(shares, default=0):.1%}")
            for name, status, share, match, reasons in rows:
                if status != "fixed" or reasons or (share is not None and share < 0.95):
                    print(f"      {name} {status} share {share} above chance {match:.0%} {reasons}")
        print("== wrong episode on purpose")
        jobs = [(a, b, data[a][0], data[b][1], data[a][2]) for a in names for b in names if a.split("-")[0] != b.split("-")[0]]
        results = list(pool.map(swapped, jobs, chunksize=8))
        accepted = [r for r in results if r[2] != "review"]
        print(f"{len(results)} pairs, wrongly accepted {len(accepted)} {accepted}, "
              f"highest above chance {max(r[3] for r in results):.0%}, {time.time() - began:.0f}s in all")


if __name__ == "__main__":
    main(Path(sys.argv[1]))
