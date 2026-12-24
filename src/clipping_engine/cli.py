"""Unified CLI for clipping-engine."""

from __future__ import annotations

import argparse
import json
import os
import shutil
import sys
from pathlib import Path
from typing import Optional

from clipping_engine import __version__
from clipping_engine.board import Board
from clipping_engine.brand import PLAIN, load_brands
from clipping_engine.compliance import (
    audit_rendered_clip,
    clip_limits,
    find_campaign,
    post_caption,
)
from clipping_engine.feedback import (
    learn_hook_weights,
    load_hook_weights,
    load_metrics,
    save_hook_weights,
)
from clipping_engine.hooks import HOOK_TAGS, OLLAMA_MODEL, has_ollama_model, select_clips
from clipping_engine.ingest import ingest_source, probe_video, slugify
from clipping_engine.notify import Notifier
from clipping_engine.overlays import has_pillow
from clipping_engine.render import (
    LAYOUTS,
    has_subtitle_burn_support,
    has_videotoolbox,
    render_clip,
)
from clipping_engine.scenes import detect_scene_cuts, has_scenedetect
from clipping_engine.studio import start_studio
from clipping_engine.tracking import face_backend
from clipping_engine.transcribe import has_faster_whisper, has_mlx_whisper, transcribe_video
from clipping_engine.watcher import watch_inbox


def _project_root() -> Path:
    return Path(__file__).resolve().parents[2]


def _board(root: Path) -> Board:
    # NTFY_TOPIC is set by the cloud watcher in .github/workflows.
    topic = os.environ.get("NTFY_TOPIC", "")
    return Board(root, Notifier(root / "work" / "notifications.json", secret_topic=topic))


def _cmd_doctor(_args: argparse.Namespace) -> int:
    on_mac = sys.platform == "darwin"
    faces = face_backend()
    checks = {
        "ffmpeg": shutil.which("ffmpeg") is not None,
        "ffprobe": shutil.which("ffprobe") is not None,
        "yt-dlp": shutil.which("yt-dlp") is not None,
        "Pillow burn-in overlays": has_pillow(),
        "Auto Speaker face finder": faces is not None,
        "ffmpeg libass (optional)": has_subtitle_burn_support(),
        "faster-whisper (optional)": has_faster_whisper(),
        "scenedetect (optional)": has_scenedetect(),
        "Ollama re-rank (optional)": has_ollama_model(),
    }
    if on_mac:
        checks["h264_videotoolbox (M1 HW)"] = has_videotoolbox()
        checks["mlx-whisper (M1 Metal opt)"] = has_mlx_whisper()
    print(f"=== clipping-engine v{__version__} toolchain doctor ===")
    required_ok = True
    for name, ok in checks.items():
        status = "OK" if ok else "MISSING"
        print(f"  {name:28s} {status}")
        if name in {"ffmpeg", "ffprobe", "yt-dlp"} and not ok:
            required_ok = False
    if not required_ok:
        fix = "brew install ffmpeg yt-dlp" if on_mac else "winget install Gyan.FFmpeg yt-dlp.yt-dlp"
        print(f"\nInstall missing required tools before running. For example: {fix}")
        return 1
    print()
    if on_mac and checks["h264_videotoolbox (M1 HW)"]:
        print("Turbo: Apple Silicon VideoToolbox hardware encoding ENABLED.")
    if checks["Pillow burn-in overlays"]:
        print("Captions: Pillow RGBA Frame-1 Hook Banner + bold captions ENABLED (no libass needed).")
    # Name this exact Python: the Mac launcher uses /usr/bin/python3, not Homebrew's.
    pip = f"{sys.executable} -m pip install"
    if faces == "mediapipe":
        print("Auto Speaker: mediapipe reads the lips to find who is talking.")
    else:
        print(f"Auto Speaker: {faces or 'center crop only'}. To track lips: {pip} mediapipe")
    whisper = "mlx-whisper" if on_mac else "faster-whisper"
    if not (has_mlx_whisper() or has_faster_whisper()):
        print(f"Note: Uses .vtt/.srt captions (0 compute). For raw MP4s without captions: {pip} {whisper}")
    if not checks["Ollama re-rank (optional)"]:
        print(f"Note: --ollama needs a running Ollama and: ollama pull {OLLAMA_MODEL}")
    return 0


def _cmd_run(args: argparse.Namespace) -> int:
    root = Path(args.workdir).resolve() if args.workdir else _project_root()
    work_dir = root / "work"
    campaign = None
    if args.campaign is not None:
        try:
            campaign = find_campaign(_board(root).campaigns(), args.campaign)
        except ValueError as exc:
            print(exc, file=sys.stderr)
            return 2
        print(f"Campaign: {campaign.name}")
        for warning in campaign.warnings:
            print(f"  Warning: {warning}")
    brand = PLAIN
    if args.client is not None:
        brands = load_brands(root)
        if slugify(args.client) not in brands:
            known = ", ".join(b.name for b in brands.values()) or "none yet"
            print(f"No client '{args.client}'. Saved in the Studio: {known}", file=sys.stderr)
            return 2
        brand = brands[slugify(args.client)]
    min_sec, max_sec = clip_limits(campaign)
    min_sec = args.min_sec if args.min_sec is not None else min_sec
    max_sec = args.max_sec if args.max_sec is not None else max_sec
    if min_sec > max_sec:
        print(f"The minimum length ({min_sec:g}s) is above the maximum ({max_sec:g}s).", file=sys.stderr)
        return 2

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
    candidates = select_clips(
        video_path=ingest.video_path,
        meta=meta,
        segments=segments,
        scene_cuts=cuts,
        top_n=args.top_n,
        min_clip_sec=min_sec,
        max_clip_sec=max_sec,
        hook_weights=load_hook_weights(root / "data" / "hook_weights.json"),
        use_ollama=args.ollama,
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
        banner_text = args.hook_text if args.hook_text is not None else cand.suggested_title
        clip = render_clip(
            source_video=ingest.video_path,
            candidate=cand,
            segments=segments,
            output_dir=out_dir,
            layout=args.layout,
            burn_captions=not args.no_captions,
            has_audio=meta.has_audio,
            jump_cuts=not args.no_jump_cuts,
            hook_banner_text=banner_text,
            punch_zoom=args.punch_zoom,
            prefer_hw=not args.software_encode,
            opening_punch=args.opening_punch,
            progress_bar=args.progress_bar,
            vignette=args.vignette,
            scene_cuts=cuts,
            min_duration=(campaign.min_sec or 0.0) if campaign else 0.0,
            brand=brand,
        )
        if clip.layout != args.layout:
            print(f"  Clip #{cand.rank}: no face to follow, so it uses the center crop.")
        item = clip.to_dict()
        item["compliance"] = audit_rendered_clip(
            Path(clip.video_path),
            min_sec=max(5.0, min_sec * 0.5),
            max_sec=max(65.0, max_sec + 5.0),
            require_audio=meta.has_audio,
            campaign=campaign,
        ).to_dict()
        if campaign is not None:
            item["post_caption"] = post_caption(banner_text or cand.suggested_title, campaign)
        rendered.append(item)

    kit = {
        "source": str(ingest.video_path),
        "slug": ingest.slug,
        "duration_sec": round(meta.duration, 2),
        "scene_cuts_detected": len(cuts),
        "transcript_segments": len(segments),
        "layout": args.layout,
        "client": brand.slug if args.client is not None else "",
        "campaign": campaign.to_dict() if campaign else None,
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
    data_dir = _project_root() / "data"
    campaigns = _board(_project_root()).campaigns()
    clips, warnings = load_metrics(data_dir / "metrics.csv")
    total_payout = sum(c.payout_usd for c in clips)

    print(f"=== clipping-engine v{__version__} status ===")
    for campaign in campaigns:
        warnings.extend(f"{campaign.name}: {w}" for w in campaign.warnings)
    for warning in warnings:
        print(f"  Warning: {warning}")
    print(f"  Active campaigns : {len(campaigns)}")
    print(f"  Clips logged     : {len(clips)}")
    print(f"  Total views      : {sum(c.views for c in clips):,.0f}")
    print(f"  Total payout USD : ${total_payout:,.2f} (split: ${total_payout / 2:,.2f} each)")
    print("  Monthly goal     : €5,000 gross (€2,500 each)")
    return 0


def _cmd_campaigns(args: argparse.Namespace) -> int:
    root = Path(args.workdir).resolve() if args.workdir else _project_root()
    board = _board(root)
    try:
        board.refresh()
    except (OSError, ValueError) as exc:
        print(f"Could not update the campaign list: {exc}", file=sys.stderr)
        if not board.state["offers"]:
            return 1
    if args.test_alert:
        board.notifier.change({"test": True})
    offers = [
        o
        for o in board.state["offers"]
        if o["kind"] != "pool" and o["rate_usd"] >= args.min_rate and (o["left_pct"] or 0) >= 10
    ]
    offers.sort(key=lambda o: -(o["left_per_clipper"] or 0))
    print(f"{'pay':>7s} {'left':>10s} {'clippers':>8s} {'left each':>10s}  campaign")
    for o in offers[: args.top_n]:
        note = " (pays only for some countries)" if o["by_country"] else ""
        print(
            f"{o['rate_usd']:7.2f} {o['left_usd'] or 0:10,.0f} {o['clippers']:8d} "
            f"{o['left_per_clipper'] or 0:10,.0f}  {o['name']}{note}"
        )
    # In the cloud nobody reads this output. Failing keeps the old memory, so the next run retries.
    return 1 if board.notifier.secret_topic and board.notifier.failed_pushes else 0


def _cmd_learn(_args: argparse.Namespace) -> int:
    data_dir = _project_root() / "data"
    clips, warnings = load_metrics(data_dir / "metrics.csv")
    for warning in warnings:
        print(f"Warning: {warning}")
    if not clips:
        print("Nothing to learn from yet. Log views, payout_usd and hook_type in data/metrics.csv first.")
        return 0

    results = learn_hook_weights(clips)
    print(f"=== hook results from {len(clips)} posted clips ===")
    print(f"  {'hook_type':20s} {'clips':>5s} {'avg views':>10s} {'payout $':>9s} {'weight':>7s}")
    for r in results:
        print(f"  {r.tag:20s} {r.clips:5d} {r.avg_views:10,.0f} {r.payout_usd:9,.2f} {r.weight:7.2f}")
    unknown = [r.tag for r in results if r.tag not in HOOK_TAGS]
    if unknown:
        print(f"Not learned, because the scorer has no such tag: {', '.join(unknown)}")
        print(f"Copy tags from 'reasons' in publish_kit.json: {', '.join(HOOK_TAGS)}")
    weights_path = data_dir / "hook_weights.json"
    save_hook_weights(results, len(clips), weights_path)
    print(f"Saved -> {weights_path} (used by run, studio and watch)")
    return 0


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="clipengine", description="Zero-budget AI clipping CLI.")
    sub = parser.add_subparsers(dest="command", required=True)

    p_doc = sub.add_parser("doctor", help="Check installed media and ML tools.")
    p_doc.set_defaults(func=_cmd_doctor)

    p_stat = sub.add_parser("status", help="Summarize campaigns and payout metrics.")
    p_stat.set_defaults(func=_cmd_status)

    p_learn = sub.add_parser("learn", help="Turn data/metrics.csv results into hook weights.")
    p_learn.set_defaults(func=_cmd_learn)

    p_cam = sub.add_parser("campaigns", help="List open paid campaigns, best room first.")
    p_cam.add_argument("--min-rate", type=float, default=1.0, help="Lowest pay per 1,000 views.")
    p_cam.add_argument("--top-n", type=int, default=15)
    p_cam.add_argument("--test-alert", action="store_true", help="Also send a test alert.")
    p_cam.add_argument("--workdir", help="Override project work root.")
    p_cam.set_defaults(func=_cmd_campaigns)

    p_stu = sub.add_parser("studio", help="Launch local Web Studio UI (http://127.0.0.1:8787).")
    p_stu.add_argument("--port", type=int, default=8787)
    p_stu.add_argument("--no-browser", action="store_true")
    p_stu.set_defaults(func=_cmd_studio)

    p_wat = sub.add_parser("watch", help="Watch inbox/ and auto-render dropped MP4 files.")
    p_wat.add_argument("--top-n", type=int, default=3)
    p_wat.add_argument("--layout", choices=LAYOUTS, default="blur")
    p_wat.add_argument("--once", action="store_true")
    p_wat.set_defaults(func=_cmd_watch)

    p_run = sub.add_parser("run", help="Process an approved video URL or local MP4.")
    p_run.add_argument("source", help="Approved campaign video URL or local file path.")
    p_run.add_argument("--subtitles", help="Optional path to .vtt/.srt file.")
    p_run.add_argument("--language", default="en", help="Caption/transcription language (default: en).")
    p_run.add_argument("--whisper-model", default="base", help="Whisper model size (mlx/faster).")
    p_run.add_argument("--top-n", type=int, default=5, help="Number of vertical clips to extract.")
    p_run.add_argument("--only-ranks", help="Comma-separated candidate ranks to render (e.g. 1,3,5).")
    p_run.add_argument("--campaign", help="Apply an active campaign from data/campaigns.csv (part of its name).")
    p_run.add_argument("--client", help="Use a client's logo, colors and font, saved in the Studio.")
    p_run.add_argument("--min-sec", type=float, help="Minimum clip length (default: campaign brief, else 20).")
    p_run.add_argument("--max-sec", type=float, help="Maximum clip length (default: campaign brief, else 58).")
    p_run.add_argument(
        "--layout",
        "--crop-mode",
        choices=LAYOUTS,
        default="blur",
        help="9:16 framing. auto_speaker follows whoever is talking.",
    )
    p_run.add_argument("--scene-threshold", type=float, default=0.35, help="Scene cut threshold (0-1).")
    p_run.add_argument("--skip-scenes", action="store_true", help="Skip scene cut detection.")
    p_run.add_argument("--no-captions", action="store_true", help="Disable burned captions.")
    p_run.add_argument("--no-jump-cuts", action="store_true", help="Disable silence jump-cut trimming.")
    p_run.add_argument("--hook-text", help="Override Frame-1 hook banner text (empty string disables).")
    p_run.add_argument("--punch-zoom", action="store_true", help="Alternate a 6%% zoom every 3s (crop and auto_speaker).")
    p_run.add_argument("--opening-punch", action="store_true", help="Push in to 1.08x over the first 1.5s.")
    p_run.add_argument("--progress-bar", action="store_true", help="Animated progress bar along the top edge.")
    p_run.add_argument("--vignette", action="store_true", help="Subtle dark corners.")
    p_run.add_argument("--ollama", action="store_true", help=f"Re-rank the top 12 with local {OLLAMA_MODEL}.")
    p_run.add_argument("--software-encode", action="store_true", help="Force libx264 instead of VideoToolbox HW.")
    p_run.add_argument("--dry-run", action="store_true", help="Rank candidates without rendering MP4s.")
    p_run.add_argument("--output", help="Override output directory.")
    p_run.add_argument("--workdir", help="Override project work root.")
    p_run.set_defaults(func=_cmd_run)
    return parser


def main(argv: Optional[list[str]] = None) -> int:
    if hasattr(sys.stdout, "reconfigure"):
        # Windows gives redirected output an old code page that cannot print every video title.
        sys.stdout.reconfigure(errors="replace")
    parser = build_parser()
    args = parser.parse_args(argv)
    return int(args.func(args))


if __name__ == "__main__":
    sys.exit(main())
