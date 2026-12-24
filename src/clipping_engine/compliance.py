"""Pre-post Vyro / Whop brief-compliance auditor for rendered vertical shorts."""

from __future__ import annotations

import json
import subprocess
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any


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
) -> ComplianceResult:
    """Inspect rendered MP4 via ffprobe and verify short-form publishing specs."""
    checks: list[dict[str, Any]] = []
    warnings: list[str] = []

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
        text=True,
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

    dur_ok = min_sec <= duration <= max_sec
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
    warnings.append("Manual check: confirm campaign hashtags/credit & zero competitor watermarks before submitting.")

    return ComplianceResult(
        passed=all(c["ok"] for c in checks),
        checks=checks,
        warnings=warnings,
    )
