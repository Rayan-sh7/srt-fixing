"""Text of picture subtitles (PGS). Failure is allowed: timing works without any text."""

import logging
import os
import struct
import subprocess
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

from .models import Block
from .system import find_tesseract
from .tracks import read_pgs_times

log = logging.getLogger(__name__)

WORKERS = 4
MARGIN = 20           # empty pixels around the text; tesseract needs some
SAME_MOMENT = 0.05    # seconds between a picture and its packet time

_PALETTE, _OBJECT, _END = 0x14, 0x15, 0x80


def _rows(data: bytes, width: int, height: int) -> bytes:
    """Undo PGS run-length coding into one colour number per pixel."""
    out, row, i = bytearray(), bytearray(), 0
    while i < len(data) and len(out) < width * height:
        first = data[i]
        i += 1
        if first:
            row.append(first)
            continue
        flags = data[i]
        i += 1
        if flags == 0:
            out += row[:width].ljust(width, b"\0")
            row = bytearray()
            continue
        count = flags & 0x3F
        if flags & 0x40:
            count = count << 8 | data[i]
            i += 1
        colour = 0
        if flags & 0x80:
            colour = data[i]
            i += 1
        row += bytes([colour]) * count
    return bytes(out).ljust(width * height, b"\0")


def decode_pgs(data: bytes) -> list[tuple[float, int, int, bytes]]:
    """(time, width, height, grey pixels) of every picture; several objects are stacked."""
    frames, palette, objects, i = [], bytearray(256), {}, 0
    while i + 13 <= len(data) and data[i:i + 2] == b"PG":
        pts, _, kind, size = struct.unpack(">IIBH", data[i + 2:i + 13])
        body = data[i + 13:i + 13 + size]
        i += 13 + size
        if len(body) < size:
            break
        if kind == _PALETTE:
            for k in range(2, size - 4, 5):
                palette[body[k]] = body[k + 1] * body[k + 4] // 255
        elif kind == _OBJECT:
            key = body[:2]
            if body[3] & 0x80:
                objects[key] = [*struct.unpack(">HH", body[7:11]), bytearray(body[11:])]
            elif key in objects:
                objects[key][2] += body[4:]
        elif kind == _END and objects:
            width = max(w for w, _, _ in objects.values())
            pixels, height = bytearray(), 0
            for w, h, coded in objects.values():
                grey = _rows(coded, w, h).translate(bytes(palette))
                for y in range(h):
                    pixels += grey[y * w:(y + 1) * w].ljust(width, b"\0")
                height += h
            frames.append((pts / 90000, width, height, bytes(pixels)))
            objects = {}
    return frames


def _read_picture(frame: tuple[float, int, int, bytes]) -> str:
    _, width, height, grey = frame
    wide = width + 2 * MARGIN
    side, edge = b"\xff" * MARGIN, b"\xff" * wide * MARGIN
    dark_on_light = grey.translate(bytes(range(255, -1, -1)))
    rows = b"".join(side + dark_on_light[y * width:(y + 1) * width] + side for y in range(height))
    image = b"P5 %d %d 255\n" % (wide, height + 2 * MARGIN) + edge + rows + edge
    done = subprocess.run([find_tesseract(), "stdin", "stdout", "-l", "eng", "--psm", "6"], input=image,
                          capture_output=True, timeout=30, env={**os.environ, "OMP_THREAD_LIMIT": "1"})
    text = done.stdout.decode("utf-8", "replace").replace("|", "I")  # a very common misreading
    return " ".join(text.split()) if done.returncode == 0 else ""


def read_pgs(path: Path) -> list[Block]:
    """Blocks of a PGS track inside a small .mkv. Texts are empty when OCR is not possible."""
    blocks = read_pgs_times(path)
    if not find_tesseract():
        log.warning("tesseract is not installed; continuing without the English text")
        return blocks
    try:
        done = subprocess.run(["ffmpeg", "-v", "error", "-nostdin", "-copyts", "-i", str(path), "-map", "0:0",
                               "-c", "copy", "-f", "sup", "-"], capture_output=True, timeout=300, check=True)
        frames = decode_pgs(done.stdout)
        with ThreadPoolExecutor(WORKERS) as pool:
            texts = list(pool.map(_read_picture, frames))
    except (OSError, subprocess.SubprocessError, IndexError, struct.error) as error:
        log.warning("OCR failed for %s: %s", path.name, error)
        return blocks
    found, i = [], 0
    for block in blocks:
        while i < len(frames) and frames[i][0] < block.start - SAME_MOMENT:
            i += 1
        hit = i < len(frames) and abs(frames[i][0] - block.start) <= SAME_MOMENT
        found.append(Block(block.start, block.end, texts[i] if hit else ""))
    return found
