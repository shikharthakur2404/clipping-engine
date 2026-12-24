"""Unified CLI for clipping-engine v0.2."""

from __future__ import annotations

import argparse
import csv
import json
import shutil
import sys
from pathlib import Path
from typing import Optional

from clipping_engine.compliance import audit_rendered_clip
from clipping_engine.hooks import build_fallback_candidates, rank_clip_candidates
from clipping_engine.ingest import ingest_source, probe_video
from clipping_engine.overlays import has_pillow
from clipping_engine.render import has_subtitle_burn_support, has_videotoolbox, render_clip
from clipping_engine.scenes import detect_scene_cuts, has_scenedetect
from clipping_engine.studio import start_studio
from clipping_engine.transcribe import has_faster_whisper, has_mlx_whisper, transcribe_video
from clipping_engine.watcher import watch_inbox


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _cmd_doctor(_args: argparse.Namespace) -> int:
    checks = {
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "ffprobe": shutil.which("ffprobe") is not None,
        "yt-dlp": shutil.which("yt-dlp") is not None,
        "h264_videotoolbox (M1 HW)": has_videotoolbox(),
        "Pillow burn-in overlays": has_pillow(),
        "ffmpeg libass (optional)": has_subtitle_burn_support(),
        "mlx-whisper (M1 Metal opt)": has_mlx_whisper(),
        "faster-whisper (optional)": has_faster_whisper(),
        "scenedetect (optional)": has_scenedetect(),
    }
    print("=== clipping-engine v0.2 toolchain doctor ===")
    required_ok = True
    for name, ok in checks.items():
        status = "OK" if ok else "MISSING"
        print(f"  {name:28s} {status}")
        if name in {"ffmpeg", "ffprobe", "yt-dlp"} and not ok:
            required_ok = False
    if not required_ok:
        print("\nInstall missing required tools before running.")
        return 1
    if checks["h264_videotoolbox (M1 HW)"]:
        print("\nTurbo: Apple Silicon VideoToolbox hardware encoding ENABLED.")
    if checks["Pillow burn-in overlays"]:
        print("Captions: Pillow RGBA Frame-1 Hook Banner + bold captions ENABLED (no libass needed).")
    if not checks["mlx-whisper (M1 Metal opt)"]:
        print("Note: Uses .vtt/.srt captions (0 compute). For raw MP4s without captions: pip install mlx-whisper")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    root = Path(args.workdir).resolve() if args.workdir else _project_root()
    work_dir = root / "work"
    ingest = ingest_source(args.source, work_dir=work_dir, language=args.language)
    meta = probe_video(ingest.video_path)

    sub_path: Optional[Path] = Path(args.subtitles).resolve() if args.subtitles else ingest.subtitle_path
    transcript_cache = work_dir / f"{ingest.slug}.transcript.json"

    segments = []
    if sub_path is not None or has_mlx_whisper() or has_faster_whisper() or transcript_cache.is_file():
        segments = transcribe_video(
            video_path=ingest.video_path,
            subtitle_path=sub_path,
            cache_path=transcript_cache,
            model_size=args.whisper_model,
            language=args.language,
        )

    cuts = [] if args.skip_scenes else detect_scene_cuts(ingest.video_path, threshold=args.scene_threshold)
    if segments:
        candidates = rank_clip_candidates(
            segments=segments,
            video_duration=meta.duration,
            scene_cuts=cuts,
            min_clip_sec=args.min_sec,
            max_clip_sec=args.max_sec,
            top_n=args.top_n,
        )
    else:
        candidates = build_fallback_candidates(
            video_duration=meta.duration,
            clip_sec=min(35.0, args.max_sec),
            top_n=args.top_n,
        )

    if args.only_ranks:
        keep = {int(x) for x in args.only_ranks.split(",") if x.strip()}
        candidates = [c for c in candidates if c.rank in keep]

    out_dir = Path(args.output).resolve() if args.output else root / "output" / ingest.slug
    out_dir.mkdir(parents=True, exist_ok=True)

    rendered = []
    for cand in candidates:
        if args.dry_run:
            continue
        clip = render_clip(
            source_video=ingest.video_path,
            candidate=cand,
            segments=segments,
            output_dir=out_dir,
            layout=args.layout,
            burn_captions=not args.no_captions,
            has_audio=meta.has_audio,
            jump_cuts=not args.no_jump_cuts,
            hook_banner_text=args.hook_text if args.hook_text is not None else cand.suggested_title,
            punch_zoom=args.punch_zoom,
            prefer_hw=not args.software_encode,
        )
        item = clip.to_dict()
        item["compliance"] = audit_rendered_clip(
            Path(clip.video_path),
            min_sec=max(5.0, args.min_sec * 0.5),
            max_sec=max(65.0, args.max_sec + 5.0),
            require_audio=meta.has_audio,
        ).to_dict()
        rendered.append(item)

    kit = {
        "source": str(ingest.video_path),
        "slug": ingest.slug,
        "duration_sec": round(meta.duration, 2),
        "scene_cuts_detected": len(cuts),
        "transcript_segments": len(segments),
        "layout": args.layout,
        "candidates": [c.to_dict() for c in candidates],
        "rendered_clips": rendered,
    }
    kit_path = out_dir / "publish_kit.json"
    kit_path.write_text(json.dumps(kit, indent=2, ensure_ascii=False), encoding="utf-8")
    print(f"Done: {len(candidates)} candidates, {len(rendered)} rendered -> {kit_path}")
    for c in candidates:
        print(f"  #{c.rank} [{c.start:6.1f}s - {c.end:6.1f}s] score={c.score:4.1f} | {c.suggested_title}")
    return 0


def _cmd_studio(args: argparse.Namespace) -> int:
    start_studio(root=_project_root(), port=args.port, open_browser=not args.no_browser)
    return 0


def _cmd_watch(args: argparse.Namespace) -> int:
    watch_inbox(root=_project_root(), top_n=args.top_n, layout=args.layout, once=args.once)
    return 0


def _cmd_status(_args: argparse.Namespace) -> int:
    root = _project_root()
    campaigns_csv = root / "data" / "campaigns.csv"
    metrics_csv = root / "data" / "metrics.csv"

    active_campaigns = 0
    if campaigns_csv.is_file():
        with campaigns_csv.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                if row.get("status", "").strip().lower() not in {"", "template", "closed"}:
                    active_campaigns += 1

    clips_posted = 0
    total_views = 0
    total_payout = 0.0
    if metrics_csv.is_file():
        with metrics_csv.open(encoding="utf-8", newline="") as fh:
            for row in csv.DictReader(fh):
                if row.get("notes", "").strip() == "template_row":
                    continue
                clips_posted += 1
                total_views += int(row.get("views") or 0)
                total_payout += float(row.get("payout_usd") or 0.0)

    print("=== clipping-engine v0.2 status ===")
    print(f"  Active campaigns : {active_campaigns}")
    print(f"  Clips logged     : {clips_posted}")
    print(f"  Total views      : {total_views:,}")
    print(f"  Total payout USD : ${total_payout:,.2f} (split: ${total_payout / 2:,.2f} each)")
    print("  Monthly goal     : €5,000 gross (€2,500 each)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clipengine", description="Zero-budget AI clipping CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Check installed media and ML tools.")
    p_doc.set_defaults(func=_cmd_doctor)

    p_stat = sub.add_parser("status", help="Summarize campaigns and payout metrics.")
    p_stat.set_defaults(func=_cmd_status)

    p_stu = sub.add_parser("studio", help="Launch local Web Studio UI (http://127.0.0.1:8787).")
    p_stu.add_argument("--port", type=int, default=8787)
    p_stu.add_argument("--no-browser", action="store_true")
    p_stu.set_defaults(func=_cmd_studio)

    p_wat = sub.add_parser("watch", help="Watch inbox/ and auto-render dropped MP4 files.")
    p_wat.add_argument("--top-n", type=int, default=3)
    p_wat.add_argument("--layout", choices=["blur", "crop"], default="blur")
    p_wat.add_argument("--once", action="store_true")
    p_wat.set_defaults(func=_cmd_watch)

    p_run = sub.add_parser("run", help="Process an approved video URL or local MP4.")
    p_run.add_argument("source", help="Approved campaign video URL or local file path.")
    p_run.add_argument("--subtitles", help="Optional path to .vtt/.srt file.")
    p_run.add_argument("--language", default="en", help="Caption/transcription language (default: en).")
    p_run.add_argument("--whisper-model", default="base", help="Whisper model size (mlx/faster).")
    p_run.add_argument("--top-n", type=int, default=5, help="Number of vertical clips to extract.")
    p_run.add_argument("--only-ranks", help="Comma-separated candidate ranks to render (e.g. 1,3,5).")
    p_run.add_argument("--min-sec", type=float, default=20.0, help="Minimum clip length in seconds.")
    p_run.add_argument("--max-sec", type=float, default=58.0, help="Maximum clip length in seconds.")
    p_run.add_argument("--layout", choices=["blur", "crop"], default="blur", help="9:16 layout mode.")
    p_run.add_argument("--scene-threshold", type=float, default=0.35, help="Scene cut threshold (0-1).")
    p_run.add_argument("--skip-scenes", action="store_true", help="Skip scene cut detection.")
    p_run.add_argument("--no-captions", action="store_true", help="Disable burned captions.")
    p_run.add_argument("--no-jump-cuts", action="store_true", help="Disable silence jump-cut trimming.")
    p_run.add_argument("--hook-text", help="Override Frame-1 hook banner text (empty string disables).")
    p_run.add_argument("--punch-zoom", action="store_true", help="Add 3s subtle zoom pattern interrupt (crop mode).")
    p_run.add_argument("--software-encode", action="store_true", help="Force libx264 instead of VideoToolbox HW.")
    p_run.add_argument("--dry-run", action="store_true", help="Rank candidates without rendering MP4s.")
    p_run.add_argument("--output", help="Override output directory.")
    p_run.add_argument("--workdir", help="Override project work root.")
    p_run.set_defaults(func=_cmd_run)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
