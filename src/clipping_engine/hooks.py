"""Deterministic 0-token viral hook scorer and non-overlapping clip selector."""

from __future__ import annotations

import json
import re
import shutil
import statistics
import subprocess
import urllib.request
from dataclasses import replace
from pathlib import Path
from typing import Any, Optional

from clipping_engine.models import ClipCandidate, TranscriptSegment, VideoMetadata

_CURIOSITY_PATTERNS: tuple[tuple[str, float, str], ...] = (
    (r"\b(secret|nobody|no one|never|always|mistake|wrong|truth|actually)\b", 2.0, "contrarian_hook"),
    (r"\b(how to|why you|stop doing|don't|do not|watch this|listen)\b", 1.8, "action_hook"),
    (r"(?:[$€%]|\b(?:million|billion|thousand|percent|money|rich|free|crash|viral)\b)", 1.6, "value_number"),
    (r"\b(crazy|insane|shocking|brutal|wild|unreal|impossible|changed)\b", 1.2, "high_arousal"),
    (r"\?", 1.8, "open_question"),
    (r"\b\d+(?:\.\d+)?[kKmMbB]?\b", 1.1, "numeric_anchor"),
)

_WEAK_OPENERS = ("and ", "so ", "uh ", "um ", "yeah ", "okay so ", "like i said")

# Tags that add points, so `clipengine learn` can scale them from real results.
HOOK_TAGS: tuple[str, ...] = (
    *(tag for _pattern, _weight, tag in _CURIOSITY_PATTERNS),
    "tight_opener",
    "high_pacing",
    "dynamic_cuts",
    "sweet_spot_len",
    "audio_spike",
)

_RMS_RE = re.compile(r"RMS_level=(\S+)")
_SILENCE_DB = -90.0
SPIKE_WINDOW_SEC = 0.5

OLLAMA_URL = "http://localhost:11434"
OLLAMA_MODEL = "qwen2.5:3b"  # the largest size that fits in 8 GB RAM
RERANK_POOL = 12


def audio_energy(
    video_path: Path,
    window_sec: float = SPIKE_WINDOW_SEC,
    start: float = 0.0,
    duration: Optional[float] = None,
) -> list[float]:
    """Return RMS loudness in dB for each consecutive window, measured by ffmpeg astats."""
    if shutil.which("ffmpeg") is None:
        return []
    span = ["-t", f"{duration:.3f}"] if duration is not None else []
    proc = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-ss",
            f"{start:.3f}",
            *span,
            "-i",
            str(video_path),
            "-vn",
            "-af",
            f"aformat=sample_rates=16000:channel_layouts=mono,asetnsamples=n={int(16000 * window_sec)},"
            "astats=metadata=1:reset=1,"
            "ametadata=mode=print:key=lavfi.astats.Overall.RMS_level:file=-",
            "-f",
            "null",
            "-",
        ],
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return [max(_SILENCE_DB, float(level)) for level in _RMS_RE.findall(proc.stdout)]


def find_audio_spikes(energy: list[float], window_sec: float = SPIKE_WINDOW_SEC) -> list[float]:
    """Return onset times of laughter, shouting or sudden vocal jumps.

    The bar adapts to the recording: at least 4 dB over the median speaking level, and higher
    when normal speech already swings a lot.
    """
    voiced = [db for db in energy if db > -50.0]
    if len(voiced) < 8:
        return []
    typical = statistics.median(voiced)
    spread = statistics.median(abs(db - typical) for db in voiced)
    bar = typical + max(4.0, 3.0 * spread)
    return [
        round(idx * window_sec, 3)
        for idx, db in enumerate(energy)
        if db >= bar and (idx == 0 or energy[idx - 1] < bar)
    ]


def score_opening_hook(
    text: str, hook_weights: Optional[dict[str, float]] = None
) -> tuple[float, list[str]]:
    """Score the opening 1-2 sentences for short-form retention signals."""
    learned = hook_weights or {}
    lower = text.strip().lower()
    score = 0.0
    reasons: list[str] = []

    for pattern, weight, tag in _CURIOSITY_PATTERNS:
        if re.search(pattern, lower):
            score += weight * learned.get(tag, 1.0)
            reasons.append(tag)

    word_count = len(lower.split())
    if 6 <= word_count <= 28:
        score += 1.0 * learned.get("tight_opener", 1.0)
        reasons.append("tight_opener")

    if lower.startswith(_WEAK_OPENERS):
        score -= 1.0
        reasons.append("weak_opener_penalty")

    return round(score, 2), reasons


def _make_title(hook_text: str, max_words: int = 9) -> str:
    clean = re.sub(r"\s+", " ", hook_text).strip(" .,;:")
    words = clean.split()
    if len(words) <= max_words:
        return clean
    return " ".join(words[:max_words]) + "..."


def _overlap_ratio(a_start: float, a_end: float, b_start: float, b_end: float) -> float:
    inter = max(0.0, min(a_end, b_end) - max(a_start, b_start))
    if inter <= 0:
        return 0.0
    shortest = min(a_end - a_start, b_end - b_start)
    return inter / shortest if shortest > 0 else 0.0


def rank_clip_candidates(
    segments: list[TranscriptSegment],
    video_duration: float,
    scene_cuts: list[float] | None = None,
    min_clip_sec: float = 20.0,
    max_clip_sec: float = 58.0,
    top_n: int = 5,
    max_overlap: float = 0.25,
    audio_spikes: list[float] | None = None,
    hook_weights: dict[str, float] | None = None,
) -> list[ClipCandidate]:
    """Build and rank top non-overlapping short-form clip candidates."""
    if not segments:
        return []

    cuts = scene_cuts or []
    spikes = audio_spikes or []
    learned = hook_weights or {}
    raw_scored: list[tuple[float, float, float, str, list[str]]] = []

    for idx, start_seg in enumerate(segments):
        start = max(0.0, start_seg.start - 0.15)

        # Snap start slightly closer to a nearby camera cut for cleaner openings.
        nearby_cuts = [c for c in cuts if abs(c - start) <= 0.35]
        if nearby_cuts:
            start = min(nearby_cuts, key=lambda c: abs(c - start))
        if video_duration - start < min_clip_sec:
            continue

        end_idx = idx
        collected: list[str] = []
        while end_idx < len(segments):
            seg = segments[end_idx]
            span = seg.end - start
            if span > max_clip_sec and collected:
                break
            collected.append(seg.text)
            end_idx += 1
            if span >= min_clip_sec and seg.text.rstrip().endswith((".", "!", "?")):
                break

        spoken_end = min(video_duration, segments[end_idx - 1].end + 0.2)
        if spoken_end - start < min_clip_sec * 0.75:
            continue
        # Briefs reject on length, so never offer a window outside [min_clip_sec, max_clip_sec].
        end = min(video_duration, start + max_clip_sec, max(spoken_end, start + min_clip_sec))
        duration = end - start

        opening_text = " ".join(collected[:2])
        hook_score, reasons = score_opening_hook(opening_text, learned)

        total_words = sum(len(chunk.split()) for chunk in collected)
        wps = total_words / duration if duration > 0 else 0.0
        if 2.2 <= wps <= 3.8:
            hook_score += 1.4 * learned.get("high_pacing", 1.0)
            reasons.append("high_pacing")
        elif wps < 1.3:
            hook_score -= 0.8

        # Reward clips with dynamic visual pacing (~1 cut every 4-10 seconds).
        cut_count = sum(1 for c in cuts if start < c < end)
        if duration > 0:
            cuts_per_10s = (cut_count / duration) * 10.0
            if 1.0 <= cuts_per_10s <= 3.5:
                hook_score += 0.9 * learned.get("dynamic_cuts", 1.0)
                reasons.append("dynamic_cuts")

        # Slight preference for the sweet spot of 28-48s retention windows.
        if 28.0 <= duration <= 48.0:
            hook_score += 0.6 * learned.get("sweet_spot_len", 1.0)
            reasons.append("sweet_spot_len")

        # Reward laughter, shouting and sudden energy shifts; two spikes earn the full bonus.
        spike_count = sum(1 for s in spikes if start <= s < end)
        if spike_count:
            hook_score += min(1.8, 0.9 * spike_count) * learned.get("audio_spike", 1.0)
            reasons.append("audio_spike")

        raw_scored.append((round(hook_score, 2), round(start, 2), round(end, 2), opening_text, reasons))

    raw_scored.sort(key=lambda item: (-item[0], item[1]))
    selected: list[ClipCandidate] = []
    for score, start, end, opening, reasons in raw_scored:
        if any(_overlap_ratio(start, end, c.start, c.end) > max_overlap for c in selected):
            continue
        selected.append(
            ClipCandidate(
                rank=len(selected) + 1,
                start=start,
                end=end,
                score=score,
                hook_text=opening,
                reasons=sorted(set(reasons)),
                suggested_title=_make_title(opening),
            )
        )
        if len(selected) >= top_n:
            break

    return selected


def build_fallback_candidates(
    video_duration: float,
    clip_sec: float = 35.0,
    top_n: int = 3,
) -> list[ClipCandidate]:
    """Evenly spaced fallback windows when no transcript is available."""
    if video_duration <= 5.0:
        return [
            ClipCandidate(
                rank=1,
                start=0.0,
                end=round(video_duration, 2),
                score=0.0,
                hook_text="",
                reasons=["no_transcript_fallback"],
                suggested_title="Clip 1",
            )
        ]
    window = min(clip_sec, video_duration)
    step = max(window, (video_duration - window) / max(1, top_n - 1)) if top_n > 1 else window
    out: list[ClipCandidate] = []
    for idx in range(top_n):
        start = round(min(max(0.0, idx * step), max(0.0, video_duration - window)), 2)
        end = round(min(video_duration, start + window), 2)
        if out and start < out[-1].end:
            continue
        out.append(
            ClipCandidate(
                rank=len(out) + 1,
                start=start,
                end=end,
                score=0.0,
                hook_text="",
                reasons=["no_transcript_fallback"],
                suggested_title=f"Clip {len(out) + 1}",
            )
        )
    return out


def _ollama(path: str, payload: Optional[dict[str, Any]] = None, timeout: float = 1.0) -> dict[str, Any]:
    # Bypass any system proxy so transcripts never leave this machine.
    opener = urllib.request.build_opener(urllib.request.ProxyHandler({}))
    request = urllib.request.Request(
        OLLAMA_URL + path,
        data=json.dumps(payload).encode("utf-8") if payload is not None else None,
        headers={"Content-Type": "application/json"},
    )
    with opener.open(request, timeout=timeout) as response:
        return json.load(response)


def has_ollama_model() -> bool:
    """Return True if a local Ollama server is running and has the re-rank model pulled."""
    try:
        return any(m["name"] == OLLAMA_MODEL for m in _ollama("/api/tags")["models"])
    except Exception:  # not running, or something else owns the port
        return False


def ask_ollama(prompt: str, schema: dict[str, Any], timeout: float) -> dict[str, Any]:
    """Ask the local model one question and return its answer, which has to follow ``schema``."""
    reply = _ollama(
        "/api/chat",
        {
            "model": OLLAMA_MODEL,
            "messages": [{"role": "user", "content": prompt}],
            "format": schema,
            "stream": False,
            "keep_alive": 0,  # unload at once: rendering needs the RAM
            "options": {"temperature": 0, "seed": 0, "num_ctx": 4096},
        },
        timeout=timeout,
    )
    return json.loads(reply["message"]["content"])


def rerank_with_ollama(candidates: list[ClipCandidate]) -> list[ClipCandidate]:
    """Re-order the deterministic picks with a local LLM, or return them unchanged on any problem."""
    if len(candidates) < 2:
        return candidates
    if not has_ollama_model():
        print(f"Ollama re-rank skipped: no local server with {OLLAMA_MODEL} at {OLLAMA_URL}.")
        return candidates

    ids = [str(c.rank) for c in candidates]
    openings = "\n".join(f"{c.rank}: {c.hook_text[:300]}" for c in candidates)
    try:
        verdict = ask_ollama(
            "Each line below is the opening of a short vertical video. Score how "
            "strongly each one stops a viewer from scrolling, from 0 (weak) to 10 (strong). "
            f"Reply with JSON mapping every line number to its score.\n\n{openings}",
            # One required key per clip, so the reply cannot skip or repeat one.
            {
                "type": "object",
                "properties": {i: {"type": "integer", "minimum": 0, "maximum": 10} for i in ids},
                "required": ids,
            },
            timeout=120.0,
        )
        scores = {c.rank: float(verdict[str(c.rank)]) for c in candidates}
    except Exception as exc:  # an optional extra must never break the run
        print(f"Ollama re-rank skipped: {exc!r}")
        return candidates

    # sorted() is stable, so tied scores keep the deterministic order.
    ordered = sorted(candidates, key=lambda c: -scores[c.rank])
    return [
        replace(c, rank=rank, reasons=[*c.reasons, "ollama_rerank"])
        for rank, c in enumerate(ordered, start=1)
    ]


def select_clips(
    video_path: Path,
    meta: VideoMetadata,
    segments: list[TranscriptSegment],
    scene_cuts: list[float],
    top_n: int = 5,
    min_clip_sec: float = 20.0,
    max_clip_sec: float = 58.0,
    hook_weights: Optional[dict[str, float]] = None,
    use_ollama: bool = False,
) -> list[ClipCandidate]:
    """Pick the clips to offer: scored from the transcript, or evenly spaced without one."""
    if not segments:
        return build_fallback_candidates(
            video_duration=meta.duration,
            clip_sec=min(max_clip_sec, max(35.0, min_clip_sec)),
            top_n=top_n,
        )
    ranked = rank_clip_candidates(
        segments=segments,
        video_duration=meta.duration,
        scene_cuts=scene_cuts,
        min_clip_sec=min_clip_sec,
        max_clip_sec=max_clip_sec,
        top_n=max(top_n, RERANK_POOL) if use_ollama else top_n,
        audio_spikes=find_audio_spikes(audio_energy(video_path)) if meta.has_audio else [],
        hook_weights=hook_weights,
    )
    if use_ollama:
        ranked = rerank_with_ollama(ranked[:RERANK_POOL]) + ranked[RERANK_POOL:]
    return ranked[:top_n]
