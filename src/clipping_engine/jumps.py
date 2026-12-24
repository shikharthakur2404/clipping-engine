"""Silence detection and dead-air jump-cut segment builder using native ffmpeg."""

from __future__ import annotations

import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path

from clipping_engine.models import TranscriptSegment, WordTiming

_SILENCE_START_RE = re.compile(r"silence_start:\s*(?P<ts>\d+(?:\.\d+)?)")
_SILENCE_END_RE = re.compile(r"silence_end:\s*(?P<ts>\d+(?:\.\d+)?)")


@dataclass(frozen=True)
class TimeRange:
    """Half-open interval [start, end] in seconds."""

    start: float
    end: float

    @property
    def duration(self) -> float:
        return max(0.0, self.end - self.start)


def parse_silences(stderr_text: str, total_duration: float) -> list[TimeRange]:
    """Parse ffmpeg silencedetect stderr output into TimeRange intervals."""
    silences: list[TimeRange] = []
    open_start: float | None = None

    for line in stderr_text.splitlines():
        m_start = _SILENCE_START_RE.search(line)
        if m_start:
            open_start = float(m_start.group("ts"))
            continue
        m_end = _SILENCE_END_RE.search(line)
        if m_end and open_start is not None:
            end_ts = min(total_duration, float(m_end.group("ts")))
            if end_ts > open_start:
                silences.append(TimeRange(start=round(open_start, 3), end=round(end_ts, 3)))
            open_start = None

    if open_start is not None and total_duration > open_start:
        silences.append(TimeRange(start=round(open_start, 3), end=round(total_duration, 3)))
    return silences


def detect_speech_ranges(
    source_video: Path,
    clip_start: float,
    clip_duration: float,
    noise_db: float = -32.0,
    min_silence_sec: float = 0.38,
    pad_sec: float = 0.06,
) -> list[TimeRange]:
    """Return relative [start, end] speech ranges inside [clip_start, clip_start + clip_duration]."""
    full_range = [TimeRange(start=0.0, end=round(clip_duration, 3))]
    if shutil.which("ffmpeg") is None or clip_duration <= 1.0:
        return full_range

    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-ss",
        f"{clip_start:.3f}",
        "-t",
        f"{clip_duration:.3f}",
        "-i",
        str(source_video),
        "-af",
        f"silencedetect=n={noise_db:.1f}dB:d={min_silence_sec:.2f}",
        "-vn",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(
        cmd, check=False, capture_output=True, encoding="utf-8", errors="replace"
    )
    if proc.returncode != 0:
        return full_range

    silences = parse_silences(proc.stderr, total_duration=clip_duration)
    if not silences:
        return full_range

    speech: list[TimeRange] = []
    cursor = 0.0
    for sil in silences:
        keep_end = min(clip_duration, sil.start + pad_sec)
        if keep_end - cursor >= 0.18:
            speech.append(TimeRange(start=round(cursor, 3), end=round(keep_end, 3)))
        cursor = max(cursor, sil.end - pad_sec)

    if clip_duration - cursor >= 0.18:
        speech.append(TimeRange(start=round(cursor, 3), end=round(clip_duration, 3)))

    # Avoid degenerate output if entire clip appears quiet (e.g. ambient track).
    kept_total = sum(r.duration for r in speech)
    if not speech or kept_total < clip_duration * 0.25:
        return full_range

    # Merge touching ranges created by padding overlap.
    merged: list[TimeRange] = []
    for rng in speech:
        if merged and rng.start <= merged[-1].end + 0.04:
            merged[-1] = TimeRange(start=merged[-1].start, end=max(merged[-1].end, rng.end))
        else:
            merged.append(rng)
    return merged


def remap_segments_to_speech(
    segments: list[TranscriptSegment],
    clip_start: float,
    clip_end: float,
    speech_ranges: list[TimeRange],
) -> list[TranscriptSegment]:
    """Shift absolute transcript segments onto the compacted jump-cut timeline."""
    if not speech_ranges:
        return []

    def _map_time(rel_t: float) -> float | None:
        offset = 0.0
        for rng in speech_ranges:
            if rng.start <= rel_t <= rng.end:
                return round(offset + (rel_t - rng.start), 3)
            if rel_t < rng.start:
                return round(offset, 3)
            offset += rng.duration
        return round(offset, 3)

    remapped: list[TranscriptSegment] = []
    for seg in segments:
        if seg.end <= clip_start or seg.start >= clip_end:
            continue
        new_words: list[WordTiming] = []
        for w in seg.words:
            if w.end <= clip_start or w.start >= clip_end:
                continue
            r_start = max(0.0, w.start - clip_start)
            r_end = min(clip_end - clip_start, w.end - clip_start)
            ms = _map_time(r_start)
            me = _map_time(r_end)
            if ms is None or me is None or me <= ms:
                continue
            new_words.append(WordTiming(text=w.text, start=ms, end=me))
        if new_words:
            remapped.append(
                TranscriptSegment(
                    start=new_words[0].start,
                    end=new_words[-1].end,
                    text=" ".join(w.text for w in new_words),
                    words=new_words,
                )
            )
    return remapped


def compacted_duration(speech_ranges: list[TimeRange]) -> float:
    """Return total duration after concatenating speech_ranges."""
    return round(sum(r.duration for r in speech_ranges), 3)


def keep_min_duration(speech_ranges: list[TimeRange], min_total: float) -> list[TimeRange]:
    """Put back the shortest silences until the clip is at least min_total seconds long."""
    ranges = list(speech_ranges)
    while len(ranges) > 1 and compacted_duration(ranges) < min_total:
        gap = min(range(len(ranges) - 1), key=lambda i: ranges[i + 1].start - ranges[i].end)
        ranges[gap : gap + 2] = [TimeRange(ranges[gap].start, ranges[gap + 1].end)]
    return ranges
