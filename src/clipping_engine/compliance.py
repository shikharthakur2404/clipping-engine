"""Vyro / Whop campaign briefs and the pre-post QA audit for rendered vertical shorts."""

from __future__ import annotations

import json
import re
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

from clipping_engine.sheets import parse_number, read_rows

_INACTIVE_STATUSES = {"", "template", "closed"}
# Bavaria's media authority wants the label at the very start of the text and, for German channels,
# in German: https://www.blm.de/files/pdf2/251016_blm_obacht_ausgabe05-v251017.pdf (page 3).
GERMAN_AD_LABEL = re.compile(r"[^\w#]*#?(anzeige|werbung)\b", re.I)
AD_LABEL = re.compile(r"[^\w#]*(#?(anzeige|werbung)|#(ad|sponsored|paidpartnership))\b", re.I)
MIN_POOL_PCT = 40.0


@dataclass(frozen=True)
class Campaign:
    """One active row of data/campaigns.csv with the brief rules the pipeline applies."""

    name: str
    cpm_usd: str
    pool_remaining_pct: Optional[float]
    min_sec: Optional[float]
    max_sec: Optional[float]
    required_hashtags: list[str]
    credit_note: str
    brief_rules: str
    warnings: list[str]
    url: str = ""  # the campaign's own page

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def _number(row: dict[str, str], column: str, warnings: list[str]) -> Optional[float]:
    raw = row.get(column, "")
    try:
        return parse_number(raw) if raw else None
    except ValueError:
        warnings.append(f"{column} '{raw}' is not a plain number, so it was ignored.")
        return None


def load_campaigns(
    csv_path: Path, live: Optional[dict[str, dict[str, Any]]] = None
) -> list[Campaign]:
    """Return the active campaigns, skipping template and closed rows.

    ``live`` maps campaign pages to their current budget and status, which beat the typed-in ones.
    """
    campaigns: list[Campaign] = []
    for _line, row in read_rows(csv_path):
        if row.get("status", "").lower() in _INACTIVE_STATUSES:
            continue
        warnings: list[str] = []
        links = (row.get("campaign_url", ""), row.get("source_url_or_path", ""))
        url = next((link for link in links if "/campaigns/" in link), "")
        now = (live or {}).get(url, {})
        pool = _number(row, "pool_remaining_pct", warnings)
        pool = now.get("left_pct", pool)
        if not now.get("open", True):
            warnings.append("It has stopped accepting clips, so new posts earn nothing.")
        if pool is not None and pool < MIN_POOL_PCT:
            warnings.append(
                f"Only {pool:g}% of the pool is left (under {MIN_POOL_PCT:g}%): "
                "it may run dry before your clips are paid."
            )
        min_sec = _number(row, "min_sec", warnings)
        max_sec = _number(row, "max_sec", warnings)
        if min_sec is not None and max_sec is not None and min_sec > max_sec:
            warnings.append(f"min_sec {min_sec:g} is above max_sec {max_sec:g}, so both were ignored.")
            min_sec = max_sec = None
        tags = re.split(r"[\s,;]+", row.get("required_hashtags", ""))
        name_parts = (row.get("platform"), row.get("creator_or_brand"))
        campaigns.append(
            Campaign(
                name=" / ".join(part for part in name_parts if part),
                cpm_usd=row.get("cpm_usd", ""),
                pool_remaining_pct=pool,
                min_sec=min_sec,
                max_sec=max_sec,
                required_hashtags=["#" + tag.lstrip("#") for tag in tags if tag.strip("#")],
                credit_note=row.get("credit_note", ""),
                brief_rules=row.get("brief_rules", ""),
                warnings=warnings,
                url=url,
            )
        )
    return campaigns


def find_campaign(campaigns: list[Campaign], query: str) -> Campaign:
    """Match an active campaign by full name, else by part of it. Raises ValueError unless one fits."""
    wanted = query.strip().lower()
    matches = [c for c in campaigns if c.name.lower() == wanted] or [
        c for c in campaigns if wanted in c.name.lower()
    ]
    if len(matches) != 1:
        active = ", ".join(c.name for c in campaigns) or "none"
        raise ValueError(
            f"'{query}' matches {len(matches)} active campaigns in data/campaigns.csv. Active: {active}"
        )
    return matches[0]


def clip_limits(campaign: Optional[Campaign]) -> tuple[float, float]:
    """Return the (min, max) clip length to look for: the brief's limits, else 20-58 s."""
    low = campaign.min_sec if campaign else None
    high = campaign.max_sec if campaign else None
    if low is None:
        low = min(20.0, (high or 58.0) / 2)
    if high is None:
        high = max(58.0, low * 1.5)
    return low, high


def post_caption(title: str, campaign: Campaign, label: str = "#ad") -> str:
    """Return ready-to-paste post text: the ad label first, then title, credit line and hashtags."""
    used = label.lower().split()
    tags = " ".join(tag for tag in campaign.required_hashtags if tag.lower() not in used)
    parts = (f"{label} {title}".strip(), campaign.credit_note, tags)
    return "\n".join(part for part in parts if part)


@dataclass(frozen=True)
class ComplianceResult:
    """Automated QA verdict before uploading to TikTok / IG Reels / Shorts."""

    passed: bool
    checks: list[dict[str, Any]]
    warnings: list[str]

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def audit_rendered_clip(
    mp4_path: Path,
    min_sec: float = 15.0,
    max_sec: float = 65.0,
    require_audio: bool = True,
    campaign: Optional[Campaign] = None,
) -> ComplianceResult:
    """Inspect rendered MP4 via ffprobe and verify short-form publishing specs.

    A campaign's own duration limits replace min_sec / max_sec.
    """
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []
    if campaign is not None:
        min_sec = campaign.min_sec if campaign.min_sec is not None else min_sec
        max_sec = campaign.max_sec if campaign.max_sec is not None else max_sec

    if not mp4_path.is_file():
        return ComplianceResult(
            passed=False,
            checks=[{"name": "file_exists", "ok": False, "detail": f"Missing {mp4_path.name}"}],
            warnings=["File does not exist."],
        )

    proc = subprocess.run(
        [
            "ffprobe",
            "-v",
            "error",
            "-print_format",
            "json",
            "-show_format",
            "-show_streams",
            str(mp4_path),
        ],
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    if proc.returncode != 0:
        return ComplianceResult(
            passed=False,
            checks=[{"name": "ffprobe_valid", "ok": False, "detail": proc.stderr.strip()[-200:]}],
            warnings=["Media unreadable."],
        )

    payload = json.loads(proc.stdout)
    streams = payload.get("streams", [])
    v_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    a_stream = next((s for s in streams if s.get("codec_type") == "audio"), None)
    duration = float(payload.get("format", {}).get("duration") or 0.0)
    size_mb = mp4_path.stat().st_size / (1024 * 1024)

    width = int(v_stream.get("width", 0)) if v_stream else 0
    height = int(v_stream.get("height", 0)) if v_stream else 0
    is_vertical = width == 1080 and height == 1920
    checks.append({"name": "resolution_1080x1920", "ok": is_vertical, "detail": f"{width}x{height}"})

    # The container can run a frame or an AAC packet past the requested length.
    dur_ok = min_sec - 0.1 <= duration <= max_sec + 0.1
    checks.append(
        {"name": "duration_window", "ok": dur_ok, "detail": f"{duration:.1f}s (target {min_sec:.0f}-{max_sec:.0f}s)"}
    )

    audio_ok = (a_stream is not None) or (not require_audio)
    checks.append({"name": "audio_stream", "ok": audio_ok, "detail": "present" if a_stream else "missing"})

    size_ok = 0.05 <= size_mb <= 250.0
    checks.append({"name": "file_size", "ok": size_ok, "detail": f"{size_mb:.2f} MB"})

    if v_stream and v_stream.get("codec_name") != "h264":
        warnings.append(f"Video codec is {v_stream.get('codec_name')}, H.264 is safest for IG/TikTok.")
    if duration > 48.0:
        warnings.append("Clip > 48s: verify audience retention remains tight on Reels/TikTok.")
    if campaign is None:
        warnings.append("Manual check: confirm campaign hashtags/credit & zero competitor watermarks before submitting.")
    else:
        warnings.extend(campaign.warnings)
        if campaign.required_hashtags:
            warnings.append("Post caption must include " + " ".join(campaign.required_hashtags))
        if campaign.credit_note:
            warnings.append(f"Post caption must also say: {campaign.credit_note}")
        if campaign.brief_rules:
            warnings.append(f"Manual check against the brief: {campaign.brief_rules}")
        warnings.append("Manual check: zero competitor watermarks before submitting.")

    return ComplianceResult(
        passed=all(c["ok"] for c in checks),
        checks=checks,
        warnings=warnings,
    )
