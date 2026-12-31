from dataclasses import dataclass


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
