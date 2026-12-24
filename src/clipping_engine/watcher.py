"""Zero-touch inbox watcher: drop an approved MP4 into inbox/ -> auto-render + macOS notify."""

from __future__ import annotations

import json
import platform
import shutil
import subprocess
import time
from pathlib import Path

from clipping_engine.compliance import audit_rendered_clip
from clipping_engine.feedback import load_hook_weights
from clipping_engine.hooks import select_clips
from clipping_engine.ingest import ingest_source, probe_video
from clipping_engine.render import render_clip
from clipping_engine.scenes import detect_scene_cuts
from clipping_engine.transcribe import has_faster_whisper, has_mlx_whisper, transcribe_video

VIDEO_EXTS = {".mp4", ".mov", ".mkv", ".webm", ".m4v"}


def _notify_macos(title: str, message: str) -> None:
    if platform.system() != "Darwin" or shutil.which("osascript") is None:
        return
    safe_title = title.replace('"', "'")
    safe_msg = message.replace('"', "'")
    subprocess.run(
        ["osascript", "-e", f'display notification "{safe_msg}" with title "{safe_title}"'],
        check=False,
        capture_output=True,
    )


def watch_inbox(
    root: Path,
    poll_sec: float = 4.0,
    top_n: int = 3,
    layout: str = "blur",
    once: bool = False,
) -> int:
    """Monitor inbox/ and automatically render top_n shorts for each new video."""
    inbox = root / "inbox"
    processed_dir = inbox / "processed"
    work_dir = root / "work"
    output_dir = root / "output"
    for d in (inbox, processed_dir, work_dir, output_dir):
        d.mkdir(parents=True, exist_ok=True)

    print(f"Watching {inbox} (Ctrl+C to stop)...")
    processed_count = 0
    while True:
        files = [p for p in sorted(inbox.iterdir()) if p.is_file() and p.suffix.lower() in VIDEO_EXTS]
        for video_path in files:
            print(f"[watch] Processing {video_path.name}...")
            ingest = ingest_source(str(video_path), work_dir=work_dir)
            meta = probe_video(ingest.video_path)
            cache = work_dir / f"{ingest.slug}.transcript.json"
            segments = []
            if ingest.subtitle_path or has_mlx_whisper() or has_faster_whisper() or cache.is_file():
                segments = transcribe_video(ingest.video_path, subtitle_path=ingest.subtitle_path, cache_path=cache)
            cuts = detect_scene_cuts(ingest.video_path)
            candidates = select_clips(
                ingest.video_path,
                meta,
                segments,
                cuts,
                top_n=top_n,
                hook_weights=load_hook_weights(root / "data" / "hook_weights.json"),
            )
            out_dir = output_dir / ingest.slug
            rendered = []
            for cand in candidates:
                clip = render_clip(
                    source_video=ingest.video_path,
                    candidate=cand,
                    segments=segments,
                    output_dir=out_dir,
                    layout=layout,
                    has_audio=meta.has_audio,
                    scene_cuts=cuts,
                )
                item = clip.to_dict()
                item["compliance"] = audit_rendered_clip(
                    Path(clip.video_path), require_audio=meta.has_audio
                ).to_dict()
                rendered.append(item)

            (out_dir / "publish_kit.json").write_text(
                json.dumps({"source": str(video_path), "rendered_clips": rendered}, indent=2, ensure_ascii=False),
                encoding="utf-8",
            )
            dest = processed_dir / video_path.name
            shutil.move(str(video_path), str(dest))
            processed_count += 1
            msg = f"Rendered {len(rendered)} short(s) from {video_path.name}"
            print(f"[watch] {msg} -> {out_dir}")
            _notify_macos("Clipping Engine", msg)

        if once:
            return processed_count
        try:
            time.sleep(poll_sec)
        except KeyboardInterrupt:
            print("\nWatcher stopped.")
            return processed_count
