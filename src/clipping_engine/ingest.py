"""Source media ingestion via yt-dlp and metadata inspection via ffprobe."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from clipping_engine.models import VideoMetadata


@dataclass(frozen=True)
class IngestResult:
    """Resolved local media path and optional downloaded subtitle path."""

    video_path: Path
    subtitle_path: Optional[Path]
    slug: str
    title: str = ""


def slugify(value: str, max_len: int = 48) -> str:
    """Convert an arbitrary title or filename into a safe filesystem slug."""
    cleaned = re.sub(r"[^a-zA-Z0-9]+", "-", value.strip().lower()).strip("-")
    if not cleaned:
        return "clip-source"
    return cleaned[:max_len].strip("-") or "clip-source"


def is_url(source: str) -> bool:
    """Return True if source looks like an HTTP(S) URL."""
    parsed = urlparse(source.strip())
    return parsed.scheme in {"http", "https"} and bool(parsed.netloc)


def _yt_dlp(*args: str) -> str:
    """Run yt-dlp and return what it prints. Raises RuntimeError with its own explanation."""
    if shutil.which("yt-dlp") is None:
        raise RuntimeError("yt-dlp is missing. The README says how to install it.")
    proc = subprocess.run(["yt-dlp", *args], capture_output=True, encoding="utf-8", errors="replace")
    if proc.returncode:
        errors = [line[7:] for line in proc.stderr.splitlines() if line.startswith("ERROR: ")]
        reason = errors[-1].split("; please report")[0] if errors else "yt-dlp could not read that link."
        raise RuntimeError(re.sub(r"^\[[^\]]+\] \S+: ", "", reason)[:300])
    return proc.stdout


@dataclass(frozen=True)
class LinkInfo:
    """What a video link leads to, found out without downloading it."""

    title: str
    seconds: float  # 0 when unknown
    finished: bool  # False while a stream or premiere is running or still to come
    subtitles: str  # the subtitle track to use, or ""


def _spoken_track(info: dict[str, Any], language: Optional[str]) -> str:
    """Pick the subtitles of what is really said.

    YouTube offers plain "en" for a German video too, but that is a translation. Its transcript of
    the spoken words ends in "-orig" and also has the timing of every word.
    """
    own = [name for name in info.get("subtitles") or {} if name != "live_chat"]
    automatic = list(info.get("automatic_captions") or {})
    spoken = [name for name in automatic if name.endswith("-orig")]
    lang = (language or info.get("language") or "").split("-")[0]
    if not lang:
        wanted = [*(spoken if len(spoken) == 1 else []), "en-orig", "en", *own]
    else:
        wanted = [f"{lang}-orig", lang, *(name for name in own if name.startswith(lang + "-"))]
    return next((name for name in wanted if name in own or name in automatic), "")


def read_link(url: str, language: Optional[str] = None) -> LinkInfo:
    """Look at a video link. Raises RuntimeError when there is no video behind it."""
    info = json.loads(_yt_dlp("--no-playlist", "--playlist-items", "1", "--skip-download", "-J", "--", url))
    info = (info.get("entries") or [info])[0]  # a channel or playlist link: take its first video
    return LinkInfo(
        title=str(info.get("title") or ""),
        seconds=float(info.get("duration") or 0),
        finished=info.get("live_status") not in ("is_live", "is_upcoming", "post_live"),
        subtitles=_spoken_track(info, language),
    )


def channel_of(url: str) -> str:
    """Return the YouTube channel id behind a channel or video link, or ""."""
    info = json.loads(_yt_dlp("--flat-playlist", "--playlist-items", "1", "-J", "--", url))
    return str(info.get("channel_id") or "")


def ingest_source(source: str, work_dir: Path, language: Optional[str] = None) -> IngestResult:
    """Resolve a local video file, or download a link with the subtitles of its own language."""
    work_dir.mkdir(parents=True, exist_ok=True)
    if not is_url(source):
        local_path = Path(source).expanduser().resolve()
        if not local_path.is_file():
            raise FileNotFoundError(f"Source video not found: {local_path}")
        return IngestResult(
            video_path=local_path,
            subtitle_path=_find_sidecar_subtitle(local_path),
            slug=slugify(local_path.stem),
            title=local_path.name,
        )

    info = read_link(source, language)
    if not info.finished:
        raise RuntimeError("That stream or premiere is not over yet. Try again afterwards.")
    subtitles = ["--write-subs", "--write-auto-subs", "--sub-langs", info.subtitles] if info.subtitles else []
    # A folder of its own, so a download can never take the place of the Studio's own files.
    template = str(work_dir / "downloads" / "%(id)s.%(ext)s")
    printed = _yt_dlp(
        *("--no-playlist", "--playlist-items", "1", "--merge-output-format", "mp4"),
        *("-f", "bv*[height<=1080][ext=mp4]+ba[ext=m4a]/b[height<=1080][ext=mp4]/b"),
        *subtitles,
        *("--sub-format", "vtt/srt", "-o", template, "--print", "after_move:filepath", "--", source),
    )
    lines = [line.strip() for line in printed.splitlines() if line.strip()]
    if not lines:
        raise RuntimeError("yt-dlp completed without reporting an output file path.")
    video_path = Path(lines[-1]).resolve()
    if not video_path.is_file():
        raise FileNotFoundError(f"Downloaded video missing: {video_path}")
    return IngestResult(
        video_path=video_path,
        subtitle_path=_find_sidecar_subtitle(video_path),
        # The title makes the folder easy to find, and the id keeps two equal titles apart.
        slug=slugify(f"{slugify(info.title, 30)}-{slugify(video_path.stem, 16)}"),
        title=info.title,
    )


def _find_sidecar_subtitle(video_path: Path) -> Optional[Path]:
    """Locate matching VTT or SRT subtitle file next to a video file."""
    parent = video_path.parent
    stem = video_path.stem
    for ext in ("vtt", "srt"):
        exact = parent / f"{stem}.{ext}"
        if exact.is_file():
            return exact
        matches = sorted(parent.glob(f"{stem}.*.{ext}"))
        if matches:
            return matches[0]
    return None


# Real video files only. Playlists can point to other files and websites, whatever their name says.
_CONTAINERS = {"mov", "matroska", "webm", "avi", "mpegts", "mpeg", "flv", "asf", "ogg", "mxf"}


def probe_video(video_path: Path) -> VideoMetadata:
    """Inspect duration, dimensions, fps, and audio stream presence with ffprobe."""
    if shutil.which("ffprobe") is None:
        raise RuntimeError("ffprobe is required to inspect media files.")

    cmd = [
        "ffprobe",
        "-v",
        "error",
        "-print_format",
        "json",
        "-show_format",
        "-show_streams",
        str(video_path),
    ]
    proc = subprocess.run(cmd, check=True, capture_output=True, encoding="utf-8", errors="replace")
    payload = json.loads(proc.stdout)
    if not _CONTAINERS.intersection(payload.get("format", {}).get("format_name", "").split(",")):
        raise RuntimeError(f"{video_path.name} is not a video file this tool can use.")
    streams = payload.get("streams", [])
    video_stream = next((s for s in streams if s.get("codec_type") == "video"), None)
    if video_stream is None:
        raise RuntimeError(f"No video stream found in: {video_path}")

    has_audio = any(s.get("codec_type") == "audio" for s in streams)
    duration = float(
        payload.get("format", {}).get("duration") or video_stream.get("duration") or 0.0
    )
    width = int(video_stream.get("width", 0))
    height = int(video_stream.get("height", 0))
    fps = _parse_rate(str(video_stream.get("r_frame_rate", "30/1")))
    return VideoMetadata(
        path=str(video_path),
        duration=duration,
        width=width,
        height=height,
        fps=fps,
        has_audio=has_audio,
    )


def _parse_rate(rate: str) -> float:
    if "/" in rate:
        num_s, den_s = rate.split("/", 1)
        den = float(den_s)
        return round(float(num_s) / den, 3) if den else 30.0
    return round(float(rate), 3) if rate else 30.0
