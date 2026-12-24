"""Deterministic 0-token viral hook scorer and non-overlapping clip selector."""

from __future__ import annotations

import re

from clipping_engine.models import ClipCandidate, TranscriptSegment

_CURIOSITY_PATTERNS: tuple[tuple[str, float, str], ...] = (
    (r"\b(secret|nobody|no one|never|always|mistake|wrong|truth|actually)\b", 2.0, "contrarian_hook"),
    (r"\b(how to|why you|stop doing|don't|do not|watch this|listen)\b", 1.8, "action_hook"),
    (r"(?:[$€%]|\b(?:million|billion|thousand|percent|money|rich|free|crash|viral)\b)", 1.6, "value_number"),
    (r"\b(crazy|insane|shocking|brutal|wild|unreal|impossible|changed)\b", 1.2, "high_arousal"),
    (r"\?", 1.8, "open_question"),
    (r"\b\d+(?:\.\d+)?[kKmMbB]?\b", 1.1, "numeric_anchor"),
)

_WEAK_OPENERS = ("and ", "so ", "uh ", "um ", "yeah ", "okay so ", "like i said")


def score_opening_hook(text: str) -> tuple[float, list[str]]:
    """Score the opening 1-2 sentences for short-form retention signals."""
    lower = text.strip().lower()
    score = 0.0
    reasons: list[str] = []

    for pattern, weight, tag in _CURIOSITY_PATTERNS:
        if re.search(pattern, lower):
            score += weight
            reasons.append(tag)

    word_count = len(lower.split())
    if 6 <= word_count <= 28:
        score += 1.0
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
) -> list[ClipCandidate]:
    """Build and rank top non-overlapping short-form clip candidates."""
    if not segments:
        return []

    cuts = scene_cuts or []
    raw_scored: list[tuple[float, float, float, str, list[str]]] = []

    for idx, start_seg in enumerate(segments):
        start = max(0.0, start_seg.start - 0.15)
        if video_duration - start < min_clip_sec:
            continue

        # Snap start slightly closer to a nearby camera cut for cleaner openings.
        nearby_cuts = [c for c in cuts if abs(c - start) <= 0.35]
        if nearby_cuts:
            start = min(nearby_cuts, key=lambda c: abs(c - start))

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

        end = min(video_duration, segments[end_idx - 1].end + 0.2)
        duration = end - start
        if duration < min_clip_sec * 0.75:
            continue

        opening_text = " ".join(collected[:2])
        hook_score, reasons = score_opening_hook(opening_text)

        total_words = sum(len(chunk.split()) for chunk in collected)
        wps = total_words / duration if duration > 0 else 0.0
        if 2.2 <= wps <= 3.8:
            hook_score += 1.4
            reasons.append("high_pacing")
        elif wps < 1.3:
            hook_score -= 0.8

        # Reward clips with dynamic visual pacing (~1 cut every 4-10 seconds).
        cut_count = sum(1 for c in cuts if start < c < end)
        if duration > 0:
            cuts_per_10s = (cut_count / duration) * 10.0
            if 1.0 <= cuts_per_10s <= 3.5:
                hook_score += 0.9
                reasons.append("dynamic_cuts")

        # Slight preference for the sweet spot of 28-48s retention windows.
        if 28.0 <= duration <= 48.0:
            hook_score += 0.6
            reasons.append("sweet_spot_len")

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
