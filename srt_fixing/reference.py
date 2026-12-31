"""Independent evidence: do these blocks sit where people actually speak?"""

import subprocess
from dataclasses import dataclass
from pathlib import Path

import numpy as np

from .models import Block

FRAMES = 100            # speech decisions per second
SAMPLE_RATE = 16000
VAD_STRICTNESS = 2
STEP = 5                # frames per correlation sample: 0.05 s
MAX_LAG = 60.0
TREND = 20.0            # slower changes than this (quiet and busy scenes) are removed
PEAK_WIDTH = 5.0        # seconds around the peak not counted as background
MIN_CLEAR = 5.5         # peak height in standard deviations; 575 wrong pairs reached 5.0, right ones 6.3 or more
PARTS = 3
PART_MIN_CLEAR = 4.5
STEADY = 1.0            # parts of the episode may disagree by this much


@dataclass(frozen=True)
class AudioCheck:
    offset: float   # seconds to add to the blocks
    clear: bool     # the match is far above chance
    steady: bool    # beginning, middle and end agree on the offset
    strength: float


def detect_speech(media: Path, track: int = 0) -> np.ndarray:
    """True for every 10 ms in which this audio track holds speech. Times are those of the player:
    a track that starts late or has holes in it is filled with silence, not pulled forward."""
    import webrtcvad  # only needed here, so the maths stays importable without it

    vad, size, found = webrtcvad.Vad(VAD_STRICTNESS), SAMPLE_RATE // FRAMES * 2, []
    command = ["ffmpeg", "-v", "error", "-nostdin", "-i", str(media), "-map", f"0:a:{track}",
               "-af", "aresample=async=1:first_pts=0", "-ac", "1", "-ar", str(SAMPLE_RATE), "-f", "s16le", "-"]
    with subprocess.Popen(command, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as process:
        while len(frame := process.stdout.read(size)) == size:
            found.append(vad.is_speech(frame, SAMPLE_RATE))
    if process.returncode != 0:
        raise RuntimeError(f"ffmpeg could not read the audio of {media.name}")
    return np.array(found, dtype=bool)


def _without_trend(signal: np.ndarray) -> np.ndarray:
    width = round(TREND * FRAMES / STEP)
    sums = np.cumsum(np.concatenate(([0.0], signal)))
    at = np.arange(len(signal))
    low, high = np.maximum(at - width // 2, 0), np.minimum(at + width // 2 + 1, len(signal))
    return signal - (sums[high] - sums[low]) / (high - low)


def _correlate(speech: np.ndarray, shown: np.ndarray) -> tuple[float, float]:
    """Best lag in seconds and its height above the background."""
    if speech.std() == 0 or shown.std() == 0:
        return 0.0, 0.0
    size = 2 ** int(np.ceil(np.log2(len(speech) + len(shown))))
    product = np.fft.irfft(np.fft.rfft(speech, size) * np.conj(np.fft.rfft(shown, size)), size)
    reach = round(MAX_LAG * FRAMES / STEP)
    values = np.concatenate((product[-reach:], product[:reach + 1]))
    top = int(values.argmax())
    away = np.abs(np.arange(len(values)) - top) > PEAK_WIDTH * FRAMES / STEP
    return (top - reach) * STEP / FRAMES, float((values[top] - values[away].mean()) / (values[away].std() or 1))


def check_audio(speech: np.ndarray, blocks: list[Block]) -> AudioCheck:
    usable = len(speech) // STEP * STEP
    if not blocks or not usable:
        return AudioCheck(0.0, False, False, 0.0)
    heard = speech[:usable].reshape(-1, STEP).mean(axis=1)
    shown = np.zeros(len(heard))
    for b in blocks:
        shown[max(0, round(b.start * FRAMES / STEP)):max(0, round(b.end * FRAMES / STEP))] = 1
    heard, shown = _without_trend(heard), _without_trend(shown)
    offset, strength = _correlate(heard, shown)

    steady, size = True, len(heard) // PARTS
    for i in range(PARTS):
        part = np.zeros(len(heard))
        part[i * size:(i + 1) * size] = shown[i * size:(i + 1) * size]
        lag, height = _correlate(heard, part)
        if height >= PART_MIN_CLEAR and abs(lag - offset) > STEADY:
            steady = False
    return AudioCheck(offset, strength >= MIN_CLEAR, steady, strength)
