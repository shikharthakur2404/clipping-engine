"""Learn hook weights from the real results logged in data/metrics.csv."""

from __future__ import annotations

import json
import math
import re
from dataclasses import dataclass
from pathlib import Path

from clipping_engine.hooks import HOOK_TAGS
from clipping_engine.sheets import parse_number, read_rows

MIN_CLIPS = 3
WEIGHT_MIN, WEIGHT_MAX = 0.5, 1.5


@dataclass(frozen=True)
class PostedClip:
    """One posted clip from data/metrics.csv."""

    views: int
    payout_usd: float
    hook_tags: list[str]


@dataclass(frozen=True)
class HookResult:
    """How clips carrying one hook tag performed, and the scoring multiplier it earned."""

    tag: str
    clips: int
    avg_views: float
    payout_usd: float
    weight: float


def load_metrics(metrics_csv: Path) -> tuple[list[PostedClip], list[str]]:
    """Return posted clips plus a warning for each row whose numbers cannot be read."""
    clips: list[PostedClip] = []
    warnings: list[str] = []
    for line, row in read_rows(metrics_csv):
        if row.get("notes") == "template_row":
            continue
        try:
            views = int(row.get("views") or 0)
            payout = parse_number(row.get("payout_usd") or "0")
        except ValueError:
            seen = f"views '{row.get('views')}', payout_usd '{row.get('payout_usd')}'"
            warnings.append(f"Line {line} skipped ({seen}). Use plain numbers like 12345 or 1.50.")
            continue
        tags = re.split(r"[\s,;|+]+", row.get("hook_type", "").lower())
        clips.append(PostedClip(max(0, views), max(0.0, payout), [t for t in tags if t]))
    return clips, warnings


def learn_hook_weights(clips: list[PostedClip]) -> list[HookResult]:
    """Compare each hook tag with the average clip and turn the difference into a weight.

    Weights stay within 0.5-1.5, small samples are pulled toward 1.0, and a tag seen on fewer
    than MIN_CLIPS clips keeps 1.0, so one lucky post cannot take over the ranking.
    """
    if not clips:
        return []

    def performance(group: list[PostedClip]) -> float:
        # Logs keep a single viral clip from drowning out everything else.
        return sum(math.log1p(c.views) + math.log1p(c.payout_usd) for c in group) / (2 * len(group))

    baseline = performance(clips)
    results: list[HookResult] = []
    for tag in sorted({t for c in clips for t in c.hook_tags}):
        group = [c for c in clips if tag in c.hook_tags]
        weight = 1.0
        if tag in HOOK_TAGS and len(group) >= MIN_CLIPS:
            lift = math.exp(performance(group) - baseline)
            confidence = len(group) / (len(group) + 5)
            weight = round(min(WEIGHT_MAX, max(WEIGHT_MIN, 1 + (lift - 1) * confidence)), 2)
        results.append(
            HookResult(
                tag=tag,
                clips=len(group),
                avg_views=sum(c.views for c in group) / len(group),
                payout_usd=sum(c.payout_usd for c in group),
                weight=weight,
            )
        )
    return sorted(results, key=lambda r: (-r.weight, -r.clips, r.tag))


def save_hook_weights(results: list[HookResult], clips_used: int, path: Path) -> None:
    """Write the multipliers that `run`, `studio` and `watch` pick up automatically."""
    weights = {r.tag: r.weight for r in results if r.weight != 1.0}
    payload = {"clips_used": clips_used, "weights": weights}
    path.write_text(json.dumps(payload, indent=2, sort_keys=True) + "\n", encoding="utf-8")


def load_hook_weights(path: Path) -> dict[str, float]:
    """Return learned multipliers, or {} before the first `clipengine learn`."""
    if not path.is_file():
        return {}
    try:
        weights = json.loads(path.read_text(encoding="utf-8"))["weights"]
        return {tag: min(WEIGHT_MAX, max(WEIGHT_MIN, float(w))) for tag, w in weights.items()}
    except (ValueError, TypeError, KeyError, AttributeError) as exc:
        raise ValueError(f"{path} is damaged. Run `clipengine learn` to rebuild it.") from exc
