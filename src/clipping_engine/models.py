"""Shared data models for the clipping pipeline."""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any


@dataclass(frozen=True)
class WordTiming:
    """Single word with start and end timestamps in seconds."""

    text: str
    start: float
    end: float


@dataclass(frozen=True)
class TranscriptSegment:
    """Continuous spoken segment with optional word-level timings."""

    start: float
    end: float
    text: str
    words: list[WordTiming] = field(default_factory=list)


@dataclass(frozen=True)
class VideoMetadata:
    """Basic media telemetry returned by ffprobe."""

    path: str
    duration: float
    width: int
    height: int
    fps: float
    has_audio: bool


@dataclass(frozen=True)
class ClipCandidate:
    """Ranked short-form candidate interval extracted from long-form media."""

    rank: int
    start: float
    end: float
    score: float
    hook_text: str
    reasons: list[str]
    suggested_title: str

    @property
    def duration(self) -> float:
        return round(self.end - self.start, 2)

    @property
    def banner(self) -> str:
        """The text to show on the clip. Without subtitles the title is only a placeholder like "Clip 1"."""
        return self.suggested_title if self.hook_text else ""

    def to_dict(self) -> dict[str, Any]:
        data = asdict(self)
        data["duration"] = self.duration
        return data


@dataclass(frozen=True)
class RenderedClip:
    """Output artifact produced for a single ranked candidate."""

    rank: int
    video_path: str
    subtitle_path: str
    start: float
    end: float
    duration: float
    score: float
    hook_text: str
    suggested_title: str
    reasons: list[str]
    layout: str = "blur"  # framing actually used: auto_speaker reports "crop" when no face was found

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)
