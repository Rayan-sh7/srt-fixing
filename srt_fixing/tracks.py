"""Finding, extracting, reading and writing subtitle tracks. Never modifies an original."""

import json
import os
import re
import subprocess
from pathlib import Path

from .models import Block, Track
from .system import UTF8

TEXT_CODECS = {"subrip", "ass", "ssa", "mov_text", "webvtt"}
PGS_CODEC = "hdmv_pgs_subtitle"
ARABIC = {"ara", "ar"}
ENGLISH = {"eng", "en"}

OUTPUT_SUFFIX = ".fixed.ar.srt"
EMBED_TITLE = "Arabic (SRT Fixing)"  # marks tracks we added, so they are never used as a source

EXTERNAL_TAGS = {"ar", "ara", "hi", "sdh"}
PGS_CLEAR_MAX_BYTES = 200  # a PGS packet this small only clears the screen
PGS_DEFAULT_SECONDS = 3.0

_TIME = r"(\d+):(\d{1,2}):(\d{1,2})[,.](\d{1,3})"
_HEADER = re.compile(rf"(?:^[ \t]*\d+[ \t]*\n)?^[ \t]*{_TIME}[ \t]*-->[ \t]*{_TIME}[^\n]*(?:\n|\Z)", re.M)
_SOUND = re.compile(r"\([^()]*\)|\[[^\[\]]*\]|[♪♫#\s\-]+")

_LYRICS = re.compile("[♪♫]")
_ASIDE = re.compile(r"comment|descri", re.I)  # audio tracks that talk over the film

_ARABIC_SCRIPT = re.compile("[\u0621-\u064a\u066e-\u06d3]")
_FOREIGN_LETTERS = re.compile("[\u067e\u0686\u0698\u06a9\u06af\u06cc\u0679\u06ba\u06d2]")  # Persian and Urdu only


# ── SRT text ──────────────────────────────────────────────────────────────────
def _seconds(h: str, m: str, s: str, ms: str) -> float:
    return (int(h) * 3_600_000 + int(m) * 60_000 + int(s) * 1000 + int(ms.ljust(3, "0"))) / 1000


def parse_srt(content: str) -> list[Block]:
    """Blocks are split on their time lines, so blank lines inside a text survive."""
    content = content.lstrip("\ufeff").replace("\r\n", "\n").replace("\r", "\n")
    headers = list(_HEADER.finditer(content))
    blocks = []
    for i, header in enumerate(headers):
        stop = headers[i + 1].start() if i + 1 < len(headers) else len(content)
        g = header.groups()
        blocks.append(Block(_seconds(*g[:4]), _seconds(*g[4:]), content[header.end():stop].strip("\n")))
    return blocks


def _stamp(seconds: float) -> str:
    ms = round(max(seconds, 0) * 1000)
    return f"{ms // 3_600_000:02d}:{ms // 60_000 % 60:02d}:{ms // 1000 % 60:02d},{ms % 1000:03d}"


def format_srt(blocks: list[Block]) -> str:
    return "\n".join(
        f"{i}\n{_stamp(b.start)} --> {_stamp(b.end)}\n{b.text}\n" for i, b in enumerate(blocks, 1)
    )


def read_srt(path: Path) -> list[Block]:
    raw = path.read_bytes()
    if raw.startswith((b"\xff\xfe", b"\xfe\xff")):
        return parse_srt(raw.decode("utf-16"))
    try:
        return parse_srt(raw.decode("utf-8-sig"))
    except UnicodeDecodeError:
        return parse_srt(raw.decode("cp1256"))  # the usual legacy encoding of Arabic subtitles


def write_srt(path: Path, blocks: list[Block]) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = path.with_name(path.name + ".tmp")
    try:
        temp.write_text(format_srt(blocks), encoding="utf-8", newline="\n")
        os.replace(temp, path)
    finally:
        temp.unlink(missing_ok=True)


def is_arabic(blocks: list[Block]) -> bool:
    """False for Persian and other tracks mislabelled as Arabic; names may still use a foreign letter."""
    text = "".join(b.text for b in blocks)
    letters = len(_ARABIC_SCRIPT.findall(text))
    return letters > 0 and len(_FOREIGN_LETTERS.findall(text)) / letters < 0.05


def is_sound_only(text: str) -> bool:
    """True for descriptions such as "(GUNSHOT)" that carry no speech."""
    return bool(text.strip()) and not _SOUND.sub("", text)


def is_lyric(text: str) -> bool:
    return bool(_LYRICS.search(text))


# ── Finding ───────────────────────────────────────────────────────────────────
def find_external_subs(video: Path) -> list[Path]:
    """Loose Arabic .srt files whose name is the video's name plus known tags only."""
    found = []
    for path in video.parent.iterdir():
        name = path.name
        if path.suffix.lower() != ".srt" or not name.startswith(video.stem) or name.endswith(OUTPUT_SUFFIX):
            continue
        extra = name[len(video.stem):-len(".srt")]
        if not extra or (extra[0] == "." and set(extra[1:].lower().split(".")) <= EXTERNAL_TAGS):
            found.append(path)
    return sorted(found)


def list_tracks(video: Path) -> list[Track]:
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "s", "-show_entries",
         "stream=index,codec_name:stream_tags=language,title,handler_name:stream_disposition=forced,hearing_impaired",
         "-of", "json", str(video)],
        capture_output=True, **UTF8, timeout=60, check=True,
    )
    tracks = []
    for s in json.loads(done.stdout).get("streams", []):
        tags, flags = s.get("tags", {}), s.get("disposition", {})
        title = tags.get("title") or tags.get("handler_name", "")  # mp4 has only the second
        tracks.append(Track(
            index=s["index"], codec=s.get("codec_name", ""), language=tags.get("language", "").lower(), title=title,
            forced=bool(flags.get("forced")) or "forced" in title.lower(),
            sdh=bool(flags.get("hearing_impaired")) or "sdh" in title.lower(),
        ))
    return tracks


def pick_audio(video: Path) -> int:
    """Which audio track to listen to, counted among audio tracks only. The English one, because the
    reference is English and a dubbed track may even begin at another time."""
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-select_streams", "a", "-show_entries",
         "stream=index:stream_tags=language,title:stream_disposition=comment,visual_impaired", "-of", "json", str(video)],
        capture_output=True, **UTF8, timeout=60, check=True,
    )
    for place, stream in enumerate(json.loads(done.stdout).get("streams", [])):
        tags, flags = stream.get("tags", {}), stream.get("disposition", {})
        aside = flags.get("comment") or flags.get("visual_impaired") or _ASIDE.search(tags.get("title", ""))
        if tags.get("language", "").lower() in ENGLISH and not aside:
            return place
    return 0


def arabic_tracks(tracks: list[Track]) -> list[Track]:
    return [t for t in tracks
            if t.language in ARABIC and t.codec in TEXT_CODECS and not t.forced and t.title != EMBED_TITLE]


def pick_reference(tracks: list[Track]) -> Track | None:
    """English timing source: full text first, then SDH text, then PGS pictures."""
    english = [t for t in tracks if t.language in ENGLISH and not t.forced
               and (t.codec in TEXT_CODECS or t.codec == PGS_CODEC)]
    return min(english, key=lambda t: (t.codec == PGS_CODEC, t.sdh), default=None)


# ── Extracting ────────────────────────────────────────────────────────────────
def extract_tracks(video: Path, tracks: list[Track], outdir: Path) -> dict[int, Path]:
    """Copy the tracks out in one pass over the video. PGS stays as pictures in a small .mkv."""
    command, files = ["ffmpeg", "-v", "error", "-nostdin", "-y", "-i", str(video)], {}
    for t in tracks:
        is_pgs = t.codec == PGS_CODEC
        files[t.index] = outdir / f"{t.index}{'.mkv' if is_pgs else '.srt'}"
        command += ["-map", f"0:{t.index}", "-c:s", "copy" if is_pgs else "srt", str(files[t.index])]
    if files:
        subprocess.run(command, capture_output=True, **UTF8, timeout=1800, check=True)
    return files


def read_pgs_times(path: Path) -> list[Block]:
    """Show/hide times of picture subtitles, read from packet times. Texts are empty."""
    done = subprocess.run(
        ["ffprobe", "-v", "error", "-show_entries", "packet=pts_time,size", "-of", "csv=p=0", str(path)],
        capture_output=True, **UTF8, timeout=300, check=True,
    )
    packets = [(float(t), int(size)) for t, size in (line.split(",")[:2] for line in done.stdout.split())]
    blocks = []
    for i, (start, size) in enumerate(packets):
        if size > PGS_CLEAR_MAX_BYTES:
            end = packets[i + 1][0] if i + 1 < len(packets) else start + PGS_DEFAULT_SECONDS
            blocks.append(Block(start, end, ""))
    return blocks
