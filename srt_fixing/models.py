from collections.abc import Iterable
from dataclasses import dataclass


@dataclass(frozen=True)
class Note:
    """Something to tell the user: English for the terminal, Arabic for the report."""
    en: str = ""
    ar: str = ""

    def __bool__(self) -> bool:
        return bool(self.en)

    def __str__(self) -> str:
        return self.en


def same(text: object) -> Note:
    """Names and technical errors, which read the same in both."""
    return Note(str(text), str(text))


def join(notes: Iterable[Note]) -> Note:
    notes = list(notes)
    return Note(", ".join(n.en for n in notes), "، ".join(n.ar for n in notes))


@dataclass(frozen=True)
class Block:
    """One subtitle entry. Times are in seconds."""
    start: float
    end: float
    text: str


@dataclass(frozen=True)
class Track:
    """One subtitle stream inside a video file."""
    index: int
    codec: str
    language: str
    title: str
    forced: bool
    sdh: bool


@dataclass(frozen=True)
class Quality:
    """Distance between paired Arabic and English starts."""
    median: float   # seconds
    within: float   # share of pairs at most half a second apart


@dataclass(frozen=True)
class Fit:
    """new_time = old_time * speed + offset. Score is the share of blocks that matched."""
    speed: float
    offset: float
    score: float
