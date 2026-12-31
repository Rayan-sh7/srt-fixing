"""Putting the corrected subtitle inside the video.

The original is replaced only by a copy that proved to hold every old track, byte for byte, plus
the new one. Until that moment nothing is touched, so any failure leaves the video as it was.
"""

import json
import logging
import os
import shutil
import subprocess
import tempfile
import threading
import time
from collections.abc import Callable
from dataclasses import dataclass, field
from pathlib import Path

from .cleanup import plain
from .library import Progress, load_state, output_of, save_state, signature_of
from .models import Block
from .system import UTF8, WINDOWS, start_quietly
from .tracks import EMBED_TITLE, extract_tracks, list_tracks, read_srt, write_srt

log = logging.getLogger(__name__)

SUBTITLE_CODECS = {".mkv": "srt", ".mp4": "mov_text", ".m4v": "mov_text"}
SPARE_BYTES = 2_000_000_000   # must stay free on top of the copy
WORKING = ".embedding"        # hidden files with this in their name are our unfinished copies
TIME_LIMIT = 0.06             # seconds a line may shift inside the video
START_LIMIT = 0.05            # seconds a track may shift against the others
TOGETHER_LIMIT = 0.15         # seconds all tracks may shift together
LENGTH_LIMIT = 1.0            # seconds the whole video may differ
PICTURE_SECONDS = 3           # decoded from the original and the copy, which must show the same
CHAPTER_CODEC = "bin_data"    # mp4 keeps chapter names as a data track, which is written anew


class CannotEmbed(Exception):
    """The reason, in the user's words. The video is untouched."""


class Stopped(Exception):
    pass


@dataclass
class EmbedRun:
    done: list[str] = field(default_factory=list)
    failed: list[tuple[str, str]] = field(default_factory=list)  # video, reason
    stopped: bool = False
    seconds: float = 0.0


# ── Reading ───────────────────────────────────────────────────────────────────
def _probe(video: Path) -> dict:
    done = subprocess.run(["ffprobe", "-v", "error", "-show_streams", "-show_chapters", "-show_format",
                           "-show_data_hash", "md5", "-of", "json", str(video)], capture_output=True, **UTF8, timeout=120, check=True)
    return json.loads(done.stdout)


def _title(stream: dict) -> str:
    tags = stream.get("tags", {})
    return tags.get("title") or tags.get("handler_name", "")


def _facts(stream: dict) -> dict:
    """What a player relies on, besides the content itself."""
    flags, tags = stream.get("disposition", {}), stream.get("tags", {})
    facts = {key: stream.get(key) for key in ("codec_type", "codec_name", "profile", "width", "height", "pix_fmt", "channels",
                                              "sample_rate", "color_transfer", "color_primaries", "color_space")}
    facts |= {key: flags.get(key, 0) for key in ("forced", "hearing_impaired", "visual_impaired", "comment", "attached_pic")}
    if stream["codec_type"] != "subtitle":  # the new subtitle takes over as the default one
        facts["default"] = flags.get("default", 0)
    if stream["codec_type"] == "audio":  # for video ffmpeg rewrites a harmless flag here, so its pictures are compared
        facts["setup"] = stream.get("extradata_hash")
    facts["side data"] = stream.get("side_data_list", [])
    return facts | {"language": tags.get("language", "und"), "title": _title(stream)}


# ── Working ───────────────────────────────────────────────────────────────────
def _run(command: list[str], stop: threading.Event) -> str:
    """ffmpeg at low priority; gives up at once when asked to stop."""
    with tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as errors, tempfile.TemporaryFile("w+", encoding="utf-8", errors="replace") as output:
        process = start_quietly(["ffmpeg", "-v", "error", "-nostdin", *command], stdout=output, stderr=errors)
        try:
            while process.poll() is None:
                if stop.wait(0.2):
                    raise Stopped
        finally:
            if process.poll() is None:
                process.kill()
                process.wait()
        if process.returncode:
            errors.seek(0)
            raise CannotEmbed(f"ffmpeg: {errors.read().strip()[-200:]}")
        output.seek(0)
        return output.read()


def _fingerprints(report: str) -> list[str]:
    """One hash per track, in order. Newer versions of ffmpeg add lines starting with #."""
    return [line.rsplit(",", 1)[1].strip() for line in report.splitlines() if not line.startswith("#")]


def _shown(blocks: list[Block], duration: float) -> list[Block]:
    """Only what can appear: lines after the end would make the video longer."""
    blocks = [Block(b.start, min(b.end, duration), b.text) for b in blocks if b.start < duration and plain(b.text)]
    return [b for b in blocks if b.end > b.start]


def _maps(indexes: list[int]) -> list[str]:
    return [part for i in indexes for part in ("-map", f"0:{i}")]


def _pictures(video: Path, stop: threading.Event) -> str:
    return _run(["-t", str(PICTURE_SECONDS), "-i", str(video), "-map", "0:V:0", "-f", "md5", "-"], stop)


def _check_copy(video: Path, copy: Path, before: dict, kept: list[dict], fingerprints: list[str], blocks: list[Block],
                folder: Path, stop: threading.Event) -> None:
    after = _probe(copy)
    ours = [s for s in after["streams"] if s["codec_type"] == "subtitle" and _title(s) == EMBED_TITLE]
    others = [s for s in after["streams"] if s not in ours and s.get("codec_name") != CHAPTER_CODEC]
    if len(ours) != 1 or not ours[0]["disposition"].get("default"):
        raise CannotEmbed("the new track was not added properly")
    # pictures may be moved to the end, so tracks are paired by their fingerprints
    found = _fingerprints(_run(["-i", str(copy), *_maps([s["index"] for s in others]), "-c", "copy",
                                "-f", "streamhash", "-hash", "md5", "-"], stop))
    if sorted(found) != sorted(fingerprints):
        raise CannotEmbed("the content of a track changed in the copy")
    def described(streams, prints):
        return sorted((mark, json.dumps(_facts(s), sort_keys=True)) for s, mark in zip(streams, prints, strict=True))
    if described(kept, fingerprints) != described(others, found):
        raise CannotEmbed("the description of a track changed in the copy")
    starts = [sorted((mark, float(s.get("start_time", 0))) for s, mark in zip(streams, prints, strict=True)
                     if s["codec_type"] in ("audio", "video") and not s["disposition"].get("attached_pic"))
              for streams, prints in ((kept, fingerprints), (others, found))]
    # some versions of ffmpeg let everything start a little later, to make room for the lead-in of the sound
    moves = [b[1] - a[1] for a, b in zip(*starts, strict=True)]
    if moves and (max(moves) - min(moves) > START_LIMIT or max(map(abs, moves)) > TOGETHER_LIMIT):
        raise CannotEmbed("sound and picture moved apart in the copy")
    if abs(float(after["format"]["duration"]) - float(before["format"]["duration"])) > LENGTH_LIMIT:
        raise CannotEmbed("the copy has another length")
    if len(after["chapters"]) != len(before["chapters"]):
        raise CannotEmbed("the chapters changed in the copy")

    if _pictures(video, stop) != _pictures(copy, stop):
        raise CannotEmbed("the picture changed in the copy")

    track = next(t for t in list_tracks(copy) if t.index == ours[0]["index"])
    written = read_srt(extract_tracks(copy, [track], folder)[track.index])
    if [plain(b.text) for b in written] != [plain(b.text) for b in blocks]:
        raise CannotEmbed("the subtitle text changed in the copy")
    if any(max(abs(a.start - b.start), abs(a.end - b.end)) > TIME_LIMIT for a, b in zip(written, blocks)):
        raise CannotEmbed("the subtitle timing changed in the copy")


def embed_video(video: Path, subtitle: Path, stop: threading.Event | None = None) -> None:
    """Replace `video` with a copy that also holds `subtitle` as its default subtitle, then remove `subtitle`."""
    stop, codec = stop or threading.Event(), SUBTITLE_CODECS.get(video.suffix.lower())
    if codec is None:
        raise CannotEmbed(f"{video.suffix} files cannot hold it")
    if WINDOWS and not os.access(video, os.W_OK):
        raise CannotEmbed("the video is marked read-only")
    size, signature = video.stat().st_size, signature_of(video)
    if shutil.disk_usage(video.parent).free < size + SPARE_BYTES:
        raise CannotEmbed("not enough free space")

    before = _probe(video)
    if any(s["codec_type"] == "data" and s.get("codec_name") != CHAPTER_CODEC for s in before["streams"]):
        raise CannotEmbed("it has a data track that cannot be copied")
    # an earlier track of ours is left out: the new one takes its place
    kept = [s for s in before["streams"] if s.get("codec_name") != CHAPTER_CODEC
            and not (s["codec_type"] == "subtitle" and _title(s) == EMBED_TITLE)]
    blocks = _shown(read_srt(subtitle), float(before["format"]["duration"]))
    if not blocks:
        raise CannotEmbed("the subtitle file is empty")

    copy = video.with_name(f".{video.stem}{WORKING}{video.suffix}")
    old_subtitles = sum(s["codec_type"] == "subtitle" for s in kept)
    options = [part for i in range(old_subtitles) for part in (f"-disposition:s:{i}", "-default")]
    new = f"s:{old_subtitles}"
    try:
        with tempfile.TemporaryDirectory(prefix="srt-embed-") as folder:
            clean = Path(folder) / "new.srt"
            write_srt(clean, blocks)
            maps = _maps([s["index"] for s in kept])
            report = _run(["-y", "-i", str(video), "-i", str(clean),
                           *maps, "-map", "1:0", "-c", "copy", f"-c:{new}", codec, *options, f"-disposition:{new}", "default",
                           f"-metadata:s:{new}", "language=ara",
                           f"-metadata:s:{new}", ("title=" if codec == "srt" else "handler_name=") + EMBED_TITLE,
                           "-strict", "unofficial", str(copy),  # unofficial: Dolby Vision in mp4
                           *maps, "-c", "copy", "-f", "streamhash", "-hash", "md5", "-"], stop)
            _check_copy(video, copy, before, kept, _fingerprints(report), blocks, Path(folder), stop)
        if signature_of(video) != signature:
            raise CannotEmbed("the video changed while embedding")
        with copy.open("r+b") as handle:  # Windows can only flush a file that is open for writing
            os.fsync(handle.fileno())
        shutil.copymode(video, copy)
        try:
            os.replace(copy, video)
        except PermissionError:
            raise CannotEmbed("the video is open in another program, or may not be changed") from None
    finally:
        copy.unlink(missing_ok=True)
    subtitle.unlink(missing_ok=True)


# ── The library ───────────────────────────────────────────────────────────────
def embeddable(root: Path, state_dir: Path, only: str = "") -> list[str]:
    """Checked videos whose corrected subtitle still lies beside them, unchanged since the check."""
    names = []
    for name, known in sorted(load_state(state_dir).items()):
        video = root / name
        if (only.casefold() in name.casefold() and isinstance(known, dict) and not known.get("open")
                and video.suffix.lower() in SUBTITLE_CODECS and video.is_file() and output_of(video).is_file()
                and known.get("signature") == signature_of(video)):
            names.append(name)
    return names


def embed_library(root: Path, state_dir: Path, names: list[str], stop: threading.Event | None = None,
                  on_progress: Callable[[Progress], None] | None = None) -> EmbedRun:
    """One video after another, because each needs free space for a whole copy. Blocking: call it from a thread."""
    began, stop, run = time.monotonic(), stop or threading.Event(), EmbedRun()
    tell = on_progress or (lambda progress: None)
    for left in root.rglob(f".*{WORKING}.*"):  # from a run that was cut off
        if left.suffix.lower() in SUBTITLE_CODECS and left.stem.endswith(WORKING):
            left.unlink()
    for i, name in enumerate(names):
        if stop.is_set():
            run.stopped = True
            break
        tell(Progress(i, len(names), Path(name).stem))
        video = root / name
        try:
            embed_video(video, output_of(video), stop)
            state = load_state(state_dir)  # the video is new now, but there is nothing to check in it again
            state[name] = {**state.get(name, {}), "signature": signature_of(video)}
            save_state(state_dir, state)
            run.done.append(name)
        except Stopped:
            run.stopped = True
            break
        except CannotEmbed as error:
            run.failed.append((name, str(error)))
        except Exception as error:
            log.exception("Could not embed into %s", name)
            run.failed.append((name, f"{type(error).__name__}: {error}"))
    run.seconds = round(time.monotonic() - began, 1)
    return run
