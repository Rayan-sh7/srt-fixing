"""Whole videos and the whole library: choosing tracks, writing results, remembering what is done."""

import hashlib
import json
import logging
import multiprocessing
import os
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from concurrent.futures import FIRST_COMPLETED, Executor, Future, ProcessPoolExecutor, wait
from dataclasses import asdict, dataclass, field
from datetime import datetime
from pathlib import Path

from .models import Block, Note, Quality, join, same
from .ocr import read_pgs
from .pipeline import Repair, repair_timing
from .reference import detect_speech
from .system import UTF8, find_tesseract, start_worker, stop_workers, wait_for
from .tracks import (
    EMBED_TITLE, OUTPUT_SUFFIX, PGS_CODEC, arabic_tracks, extract_tracks, find_external_subs, format_srt, is_arabic, list_tracks,
    parse_srt, pick_audio, pick_reference, read_srt, write_srt,
)

log = logging.getLogger(__name__)

VIDEO_SUFFIXES = {".mkv", ".mp4", ".m4v", ".ts", ".mov", ".avi"}
WORKERS = 3
ENGINE_VERSION = 3      # raise it when results would change, and every video is checked again
EMBEDDED_SHARE = 0.98   # of the lines must be in the embedded track to call it the same result
MOVED = 0.05            # seconds; smaller changes are not counted as changes


@dataclass
class Line:
    """A subtitle line mentioned in the report."""
    time: float
    text: str


@dataclass
class VideoResult:
    path: str                        # relative to the library
    status: str                      # fixed, healthy, review, skipped or error
    reason: Note = Note()            # what was wrong, or why nothing was done
    notes: list[Note] = field(default_factory=list)
    before: Quality | None = None
    after: Quality | None = None
    blocks: int = 0
    moved: int = 0
    removed: list[Line] = field(default_factory=list)
    uncertain: list[Line] = field(default_factory=list)
    overlaps: int = 0
    missing: list[tuple[float, float]] = field(default_factory=list)
    reference_shift: float = 0.0
    audio_offset: float | None = None
    unread: bool = False             # the English is made of pictures, and tesseract is not there to read them
    output: str = ""
    proposal: str = ""               # SRT text the user may accept; moved to its own file by run_library
    duration: float = 0.0            # of the video, in seconds
    seconds: float = 0.0             # spent on it


@dataclass
class Reminder:
    """An unchanged video that still waits for the user."""
    path: str
    reason: Note


@dataclass
class Case:
    """A video that waits for the user's decision."""
    key: str                         # short name for the video
    path: str
    reason: Note
    acceptable: bool                 # a corrected file is ready
    before: Quality | None = None
    after: Quality | None = None


@dataclass
class Run:
    id: str
    seconds: float = 0.0
    unchanged: int = 0
    stopped: bool = False
    results: list[VideoResult] = field(default_factory=list)
    reminders: list[Reminder] = field(default_factory=list)


@dataclass
class Progress:
    done: int
    total: int
    latest: str = ""


NO_ARABIC = Note("no Arabic text subtitle", "بدون ترجمة عربية نصية")


# ── One video ─────────────────────────────────────────────────────────────────
def video_duration(video: Path) -> float:
    done = subprocess.run(["ffprobe", "-v", "error", "-show_entries", "format=duration", "-of", "csv=p=0", str(video)],
                          capture_output=True, **UTF8, timeout=60, check=True)
    return float(done.stdout)


def _about(label: Note, what: Note) -> Note:
    return Note(f"{label.en}: {what.en}", f"{label.ar}: {what.ar}")


def _describe(repair: Repair) -> Note:
    if not repair.retimed:
        done = ([Note("credit lines removed", "انحذفت أسطر الحقوق")] * bool(repair.removed)
                + [Note("overlapping lines separated", "انفصلت الأسطر المتداخلة")] * bool(repair.overlaps))
        return join([Note("good timing", "التوقيت سليم"), *done])
    found, fit = [], repair.fit
    if abs(fit.speed - 1) > 0.0005:
        found.append(Note(f"wrong speed (x{fit.speed:.4f})", f"السرعة غلط (تصحيحها {fit.speed:.4f})"))
    if abs(fit.offset) >= 0.5:
        size, late = f"{abs(fit.offset):.1f}", fit.offset < 0
        found.append(Note(f"{size}s {'late' if late else 'early'}", f"{'متأخرة' if late else 'متقدمة'} {size} ث"))
    return join(found) or Note("drifts during the video", "انحراف متغير خلال الحلقة")


def same_times(embedded: list[Block], blocks: list[Block]) -> bool:
    """Lines that can never be shown are left out when embedding, so a few may be absent."""
    starts = {round(b.start, 1) for b in embedded}
    near = sum(bool(starts & {round(b.start + d, 1) for d in (-0.1, 0, 0.1)}) for b in blocks)
    return len(embedded) <= len(blocks) and near >= EMBEDDED_SHARE * len(blocks)


def _order(repair: Repair) -> tuple[bool, bool, float]:
    """Good timing first, then repaired, then by how well it matches."""
    return repair.status != "review", not repair.retimed, repair.match - repair.chance


def _check(video: Path, write: bool, result: VideoResult) -> None:
    tracks = list_tracks(video)
    inside, reference_track, loose = arabic_tracks(tracks), pick_reference(tracks), find_external_subs(video)
    if not inside and not loose:
        result.status, result.reason = "skipped", NO_ARABIC
        return

    ours = next((t for t in tracks if t.title == EMBED_TITLE), None)
    with tempfile.TemporaryDirectory(prefix="srt-fixing-") as folder:
        files = extract_tracks(video, [t for t in (reference_track, *inside, ours) if t], Path(folder))
        embedded = read_srt(files[ours.index]) if ours else []
        candidates: dict[tuple[Block, ...], Note] = {}
        named = [(Note(f"track {t.index}", f"المسار {t.index}"), files[t.index]) for t in inside]
        for label, path in named + [(same(p.name), p) for p in loose]:
            blocks = read_srt(path)
            if is_arabic(blocks):
                candidates.setdefault(tuple(blocks), label)  # identical copies count once
            else:
                result.notes.append(_about(label, Note("not really Arabic", "مو عربي فعلاً")))
        if not candidates:
            result.status, result.reason = "skipped", NO_ARABIC
            return
        reference = []
        if reference_track:
            pictures = reference_track.codec == PGS_CODEC
            result.unread = pictures and not find_tesseract()
            read = read_pgs if pictures else read_srt
            reference = sorted(read(files[reference_track.index]), key=lambda b: b.start)

    speech, duration = detect_speech(video, pick_audio(video)), video_duration(video)
    repairs = [(label, list(blocks), repair_timing(reference, list(blocks), duration, speech))
               for blocks, label in candidates.items()]
    repairs.sort(key=lambda item: _order(item[2]), reverse=True)
    (_, original, best), others = repairs[0], repairs[1:]
    result.notes += [_about(label, join(r.reasons)) for label, _, r in others if r.status == "review"]

    result.status, result.blocks = best.status, len(best.blocks)
    result.duration = duration
    result.before, result.after, result.audio_offset = best.before, best.after, best.audio_offset
    result.reference_shift, result.missing = best.reference_shift, best.missing
    if result.unread:
        result.notes.append(Note("the English subtitle is made of pictures; without tesseract only its times were used",
                                 "الترجمة الإنجليزية صور، وبدون Tesseract انأخذ توقيتها فقط"))
    if best.by_audio:
        result.notes.append(Note("the timing was measured on the audio itself, not on the English subtitle",
                                 "التوقيت انقاس على الصوت مباشرة، بدون الاعتماد على الإنجليزي"))
    if best.beyond:
        result.notes.append(Note(f"{best.beyond} lines come after the end of the video and are never shown",
                                 f"{best.beyond} سطر بعد نهاية الفيديو، ما راح تظهر"))
    if best.status == "review" and reference_track is None:
        result.status = "skipped"
        result.reason = Note("no English subtitle, and the audio alone could not confirm the timing",
                             "بدون ترجمة إنجليزية، والصوت لحاله ما أكد التوقيت")
    elif best.status == "review":
        result.reason = join(best.reasons)
        result.proposal = format_srt(best.proposal) if best.proposal else ""
    if best.status != "fixed":
        return
    result.reason, result.overlaps = _describe(best), best.overlaps
    result.removed = [Line(b.start, b.text) for b in best.removed]
    result.uncertain = [Line(best.blocks[i].start, best.blocks[i].text) for i in best.uncertain]
    if best.retimed:
        kept = sorted(original, key=lambda b: b.start)
        for b in best.removed:
            kept.remove(b)
        result.moved = sum(abs(a.start - b.start) > MOVED for a, b in zip(kept, best.blocks, strict=True))
    if embedded and same_times(embedded, best.blocks):
        result.status, result.reason = "healthy", Note()
        result.notes.append(Note("the corrected subtitle is inside the video already", "الترجمة المصححة مدموجة داخل الفيديو من قبل"))
        return
    if write:
        output = output_of(video)
        write_srt(output, best.blocks)
        result.output = Path(result.path).with_name(output.name).as_posix()


def check_video(video: Path, root: Path, write: bool = True) -> VideoResult:
    """Never raises: a failure becomes a result with status "error"."""
    result, began = VideoResult(name_of(video, root), "error"), time.monotonic()
    try:
        _check(video, write, result)
    except subprocess.CalledProcessError as error:
        detail = error.stderr if isinstance(error.stderr, str) else (error.stderr or b"").decode("utf-8", "replace")
        result.status, result.reason = "error", same(f"{error.cmd[0]}: {detail.strip()[-200:] or error}")
    except Exception as error:
        log.exception("Could not check %s", video.name)
        result.status, result.reason = "error", same(f"{type(error).__name__}: {error}")
    result.seconds = round(time.monotonic() - began, 1)
    return result


# ── The library ───────────────────────────────────────────────────────────────
def name_of(video: Path, root: Path) -> str:
    """Its place in the library, written with / on every system."""
    return video.relative_to(root).as_posix()


def find_videos(root: Path, only: str = "") -> list[Path]:
    if not root.is_dir():
        raise FileNotFoundError(root)
    wanted = only.casefold()
    return sorted(p for p in root.rglob("*")
                  if p.suffix.lower() in VIDEO_SUFFIXES and not p.name.startswith(".") and p.is_file()
                  and wanted in name_of(p, root).casefold())


def signature_of(video: Path) -> list:
    stats = [(p.name, p.stat()) for p in [video, *find_external_subs(video)]]
    return [ENGINE_VERSION] + [[name, s.st_size, int(s.st_mtime)] for name, s in stats]


def _save(path: Path, data: object) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    temp.write_text(json.dumps(data, ensure_ascii=False, indent=1), encoding="utf-8", newline="\n")
    os.replace(temp, path)


def output_of(video: Path) -> Path:
    return video.with_name(video.stem + OUTPUT_SUFFIX)


def save_state(state_dir: Path, state: dict) -> None:
    _save(state_dir / "state.json", state)


def load_state(state_dir: Path) -> dict:
    path = state_dir / "state.json"
    try:
        state = json.loads(path.read_text(encoding="utf-8"))
        return state if isinstance(state, dict) else {}
    except FileNotFoundError:
        return {}
    except ValueError:
        log.warning("%s is damaged; every video will be checked again", path)
        return {}


# ── Decisions ─────────────────────────────────────────────────────────────────
def key_of(name: str) -> str:
    return hashlib.sha256(name.encode()).hexdigest()[:12]


def _proposal_file(state_dir: Path, name: str) -> Path:
    return state_dir / "proposals" / f"{key_of(name)}.srt"


def _entry(result: VideoResult, signature: list) -> dict:
    """What is remembered about a checked video. "open" holds the reason while it waits for the user."""
    if result.status != "review":
        return {"signature": signature, "open": ""}
    return {"signature": signature, "open": asdict(result.reason),
            "before": asdict(result.before) if result.before else None,
            "after": asdict(result.after) if result.after else None}


def open_cases(root: Path, state_dir: Path) -> list[Case]:
    cases = []
    for name, known in sorted(load_state(state_dir).items()):
        if isinstance(known, dict) and known.get("open") and (root / name).is_file():
            before, after = (Quality(**known[k]) if known.get(k) else None for k in ("before", "after"))
            cases.append(Case(key_of(name), name, Note(**known["open"]), _proposal_file(state_dir, name).exists(), before, after))
    return cases


def decide(root: Path, state_dir: Path, key: str, accept: bool) -> str:
    """Carry out the user's choice: "accepted", "ignored", "changed" (the video or its subtitles are not
    the ones that were checked) or "gone" (nothing waits under this key). Not to be called during a run."""
    case = next((c for c in open_cases(root, state_dir) if c.key == key), None)
    if case is None or accept and not case.acceptable:
        return "gone"
    state, proposal = load_state(state_dir), _proposal_file(state_dir, case.path)
    if accept:
        video = root / case.path
        if signature_of(video) != state[case.path]["signature"]:
            return "changed"
        write_srt(output_of(video), parse_srt(proposal.read_text(encoding="utf-8")))
    state[case.path]["open"] = ""
    save_state(state_dir, state)
    proposal.unlink(missing_ok=True)
    return "accepted" if accept else "ignored"


# ── Running ───────────────────────────────────────────────────────────────────
def _new_pool(temp: str) -> Executor:
    # fresh processes, because the caller may have threads
    return ProcessPoolExecutor(WORKERS, mp_context=multiprocessing.get_context("spawn"),
                               initializer=start_worker, initargs=(temp,))


def run_library(root: Path, state_dir: Path, only: str = "", force: bool = False, write: bool = True,
                stop: threading.Event | None = None, on_progress: Callable[[Progress], None] | None = None,
                pool: Executor | None = None) -> Run:
    """Check every new or changed video. Finished videos are remembered at once, so a stopped
    run continues where it was. Blocking: call it from a thread."""
    began, stop = time.monotonic(), stop or threading.Event()
    run = Run(datetime.now().strftime("%Y%m%d-%H%M%S"))
    state, waiting = load_state(state_dir), []
    for video in find_videos(root, only):
        name, signature = name_of(video, root), signature_of(video)
        known = state.get(name)
        if not force and isinstance(known, dict) and known.get("signature") == signature:
            run.unchanged += 1
            if known.get("open"):
                run.reminders.append(Reminder(name, Note(**known["open"])))
        else:
            waiting.append((video, name, signature))

    total, waiting = len(waiting), waiting[::-1]
    temp = tempfile.TemporaryDirectory(prefix="srt-fixing-", ignore_cleanup_errors=True)
    pool, running, broken, stopped = pool or _new_pool(temp.name), {}, False, []
    tell = on_progress or (lambda progress: None)
    tell(Progress(0, total))
    try:
        while (waiting and not stop.is_set()) or running:
            while waiting and len(running) < WORKERS and not stop.is_set() and not broken:
                video, name, signature = waiting.pop()
                running[pool.submit(check_video, video, root, write)] = (name, signature)
            finished: set[Future] = wait(running, timeout=1, return_when=FIRST_COMPLETED).done if running else set()
            if stop.is_set() and not finished:
                break
            for future in finished:
                name, signature = running.pop(future)
                try:
                    result = future.result()
                except Exception as error:  # a worker process died and took the pool with it
                    result, broken = VideoResult(name, "error", Note(f"the check broke off: {error}", f"توقفت المعالجة: {error}")), True
                proposal, result.proposal = result.proposal, ""
                run.results.append(result)
                if write and result.status != "error":
                    if proposal:
                        write_srt(_proposal_file(state_dir, name), parse_srt(proposal))
                    else:
                        _proposal_file(state_dir, name).unlink(missing_ok=True)
                    state[name] = _entry(result, signature)
                    save_state(state_dir, state)
                tell(Progress(len(run.results), total, Path(name).stem))
            if broken and not running:
                pool.shutdown(wait=False)
                pool, broken = _new_pool(temp.name), False
    finally:
        run.stopped = bool(waiting or running)
        if running:
            stopped = stop_workers()
        pool.shutdown(wait=not running, cancel_futures=True)
        wait_for(stopped)
        temp.cleanup()
    run.results.sort(key=lambda r: r.path)
    run.seconds = round(time.monotonic() - began, 1)
    if write and run.results:
        _save(state_dir / "runs" / f"{run.id}.json", asdict(run))
    return run
