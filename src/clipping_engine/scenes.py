"""Scene cut detection via optional PySceneDetect with native ffmpeg fallback."""

from __future__ import annotations

import re
import shutil
import subprocess
from pathlib import Path

_PTS_TIME_RE = re.compile(r"pts_time:(?P<ts>\d+(?:\.\d+)?)")


def has_scenedetect() -> bool:
    """Return True if optional scenedetect package is importable."""
    try:
        __import__("scenedetect")
    except ImportError:
        return False
    return True


def detect_scene_cuts(video_path: Path, threshold: float = 0.35) -> list[float]:
    """Return sorted scene cut timestamps in seconds."""
    if has_scenedetect():
        return _detect_with_pyscenedetect(video_path, threshold=threshold * 75.0)
    return _detect_with_ffmpeg(video_path, threshold=threshold)


def _detect_with_pyscenedetect(video_path: Path, threshold: float) -> list[float]:
    from scenedetect import ContentDetector, detect  # type: ignore[import-not-found]

    scenes = detect(str(video_path), ContentDetector(threshold=threshold))
    return [round(float(start.get_seconds()), 3) for start, _end in scenes if start.get_seconds() > 0]


def _detect_with_ffmpeg(video_path: Path, threshold: float) -> list[float]:
    if shutil.which("ffmpeg") is None:
        return []
    cmd = [
        "ffmpeg",
        "-hide_banner",
        "-i",
        str(video_path),
        "-filter:v",
        f"select='gt(scene,{threshold:.2f})',showinfo",
        "-f",
        "null",
        "-",
    ]
    proc = subprocess.run(cmd, check=False, capture_output=True, encoding="utf-8", errors="replace")
    cuts: list[float] = []
    for match in _PTS_TIME_RE.finditer(proc.stderr):
        ts = round(float(match.group("ts")), 3)
        if ts > 0 and (not cuts or ts - cuts[-1] >= 0.4):
            cuts.append(ts)
    return cuts
