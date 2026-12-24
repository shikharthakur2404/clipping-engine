"""Transcription adapters: WebVTT/SRT zero-dependency parser and optional faster-whisper."""

from __future__ import annotations

import json
import re
from pathlib import Path
from typing import Optional

from clipping_engine.models import TranscriptSegment, WordTiming

_TIMING_RE = re.compile(
    r"(?P<start>(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})\s*-->\s*"
    r"(?P<end>(?:\d{1,2}:)?\d{2}:\d{2}[.,]\d{3})"
)
_TAG_RE = re.compile(r"<[^>]+>")


def parse_timestamp(raw: str) -> float:
    """Parse HH:MM:SS.mmm or MM:SS.mmm timestamp into seconds."""
    normalized = raw.strip().replace(",", ".")
    parts = normalized.split(":")
    if len(parts) == 3:
        hours, minutes, seconds = int(parts[0]), int(parts[1]), float(parts[2])
        return round(hours * 3600 + minutes * 60 + seconds, 3)
    if len(parts) == 2:
        minutes, seconds = int(parts[0]), float(parts[1])
        return round(minutes * 60 + seconds, 3)
    raise ValueError(f"Invalid subtitle timestamp: {raw}")


def _estimate_words(text: str, start: float, end: float) -> list[WordTiming]:
    tokens = [tok for tok in text.split() if tok]
    if not tokens or end <= start:
        return []
    span = (end - start) / len(tokens)
    words: list[WordTiming] = []
    for idx, tok in enumerate(tokens):
        w_start = round(start + idx * span, 3)
        w_end = round(end if idx == len(tokens) - 1 else start + (idx + 1) * span, 3)
        words.append(WordTiming(text=tok, start=w_start, end=w_end))
    return words


def parse_subtitle_file(subtitle_path: Path) -> list[TranscriptSegment]:
    """Parse a WebVTT or SRT subtitle file into deduplicated TranscriptSegments."""
    raw = subtitle_path.read_text(encoding="utf-8", errors="replace")
    blocks = re.split(r"\r?\n\s*\r?\n", raw.strip())
    segments: list[TranscriptSegment] = []
    prev_text = ""

    for block in blocks:
        lines = [line.strip() for line in block.splitlines() if line.strip()]
        if not lines or lines[0].startswith(("WEBVTT", "NOTE", "STYLE")):
            continue
        timing_idx = next((i for i, line in enumerate(lines) if _TIMING_RE.search(line)), None)
        if timing_idx is None:
            continue
        match = _TIMING_RE.search(lines[timing_idx])
        if match is None:
            continue
        start = parse_timestamp(match.group("start"))
        end = parse_timestamp(match.group("end"))
        if end - start < 0.08:
            continue

        body = " ".join(_TAG_RE.sub("", line) for line in lines[timing_idx + 1 :])
        body = re.sub(r"\s+", " ", body).strip()
        if not body or body == prev_text:
            continue
        # Handle rolling YouTube auto-captions where line N repeats prefix of line N+1.
        if prev_text and body.startswith(prev_text):
            cleaned_tail = body[len(prev_text) :].strip()
            prev_text = body
            if not cleaned_tail:
                continue
            body = cleaned_tail
        else:
            prev_text = body

        segments.append(
            TranscriptSegment(
                start=start,
                end=end,
                text=body,
                words=_estimate_words(body, start, end),
            )
        )
    return segments


def has_mlx_whisper() -> bool:
    """Return True if Apple Silicon mlx-whisper package is importable."""
    try:
        __import__("mlx_whisper")
    except ImportError:
        return False
    return True


def has_faster_whisper() -> bool:
    """Return True if optional faster-whisper package is importable."""
    try:
        __import__("faster_whisper")
    except ImportError:
        return False
    return True


def transcribe_video(
    video_path: Path,
    subtitle_path: Optional[Path] = None,
    cache_path: Optional[Path] = None,
    model_size: str = "base",
    language: Optional[str] = None,
) -> list[TranscriptSegment]:
    """Load transcript from cache, subtitle file, mlx-whisper (Metal), or faster-whisper."""
    if cache_path is not None and cache_path.is_file():
        return load_transcript_json(cache_path)

    if subtitle_path is not None and subtitle_path.is_file():
        segments = parse_subtitle_file(subtitle_path)
        if segments:
            if cache_path is not None:
                save_transcript_json(segments, cache_path)
            return segments

    if has_mlx_whisper():
        import mlx_whisper  # type: ignore[import-not-found]

        repo = f"mlx-community/whisper-{model_size}-mlx"
        result = mlx_whisper.transcribe(
            str(video_path),
            path_or_hf_repo=repo,
            word_timestamps=True,
            language=language or None,
        )
        segments = []
        for raw_seg in result.get("segments", []):
            text = str(raw_seg.get("text", "")).strip()
            if not text:
                continue
            words = [
                WordTiming(
                    text=str(w.get("word", "")).strip(),
                    start=round(float(w.get("start", 0.0)), 3),
                    end=round(float(w.get("end", 0.0)), 3),
                )
                for w in raw_seg.get("words", [])
                if str(w.get("word", "")).strip()
            ]
            if not words:
                words = _estimate_words(
                    text, float(raw_seg.get("start", 0.0)), float(raw_seg.get("end", 0.0))
                )
            segments.append(
                TranscriptSegment(
                    start=round(float(raw_seg.get("start", 0.0)), 3),
                    end=round(float(raw_seg.get("end", 0.0)), 3),
                    text=text,
                    words=words,
                )
            )
        if cache_path is not None:
            save_transcript_json(segments, cache_path)
        return segments

    if not has_faster_whisper():
        raise RuntimeError(
            "No subtitle file found and neither 'mlx-whisper' nor 'faster-whisper' is installed. "
            "Provide a .vtt/.srt file via --subtitles or on Apple Silicon install: "
            "pip install mlx-whisper"
        )

    from faster_whisper import WhisperModel  # type: ignore[import-not-found]

    model = WhisperModel(model_size, device="auto", compute_type="int8")
    raw_segments, _info = model.transcribe(
        str(video_path),
        language=language,
        word_timestamps=True,
        vad_filter=True,
    )
    segments = []
    for seg in raw_segments:
        text = seg.text.strip()
        if not text:
            continue
        words = [
            WordTiming(text=w.word.strip(), start=round(w.start, 3), end=round(w.end, 3))
            for w in (seg.words or [])
            if w.word.strip()
        ]
        if not words:
            words = _estimate_words(text, float(seg.start), float(seg.end))
        segments.append(
            TranscriptSegment(
                start=round(float(seg.start), 3),
                end=round(float(seg.end), 3),
                text=text,
                words=words,
            )
        )

    if cache_path is not None:
        save_transcript_json(segments, cache_path)
    return segments


def save_transcript_json(segments: list[TranscriptSegment], path: Path) -> None:
    """Persist transcript segments as UTF-8 JSON."""
    path.parent.mkdir(parents=True, exist_ok=True)
    payload = [
        {
            "start": seg.start,
            "end": seg.end,
            "text": seg.text,
            "words": [
                {"text": w.text, "start": w.start, "end": w.end}
                for w in seg.words
            ],
        }
        for seg in segments
    ]
    path.write_text(json.dumps(payload, indent=2, ensure_ascii=False), encoding="utf-8")


def load_transcript_json(path: Path) -> list[TranscriptSegment]:
    """Load cached transcript JSON back into TranscriptSegment objects."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    return [
        TranscriptSegment(
            start=float(item["start"]),
            end=float(item["end"]),
            text=str(item["text"]),
            words=[
                WordTiming(
                    text=str(w["text"]),
                    start=float(w["start"]),
                    end=float(w["end"]),
                )
                for w in item.get("words", [])
            ],
        )
        for item in raw
    ]
