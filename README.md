# clipping-engine

Zero-budget local CLI pipeline for turning approved long-form campaign videos (Vyro / Whop) into 9:16 vertical short-form clips with hook ranking, loudness normalization, and bold burned-in captions.

## Core Stack (€0)
- **Already installed & working out of the box:** `ffmpeg`, `ffprobe`, `yt-dlp`, Python 3.11+
- **Zero-download defaults:** WebVTT/SRT auto-captions from `yt-dlp` + native `ffmpeg` scene-cut detection + deterministic 0-token hook scoring.
- **Optional upgrades (for raw MP4s without captions):**
  ```zsh
  python3.11 -m venv .venv && source .venv/bin/activate
  pip install -e ".[dev,ml]"
  ```

## Quick Commands
```zsh
# Check local toolchain readiness
PYTHONPATH=src python3.11 -m clipping_engine.cli doctor

# Process a local approved campaign MP4 (or YouTube URL) into top 5 vertical 9:16 clips
PYTHONPATH=src python3.11 -m clipping_engine.cli run /path/to/source.mp4 --top-n 5 --layout blur

# Inspect workspace metrics & recent outputs
PYTHONPATH=src python3.11 -m clipping_engine.cli status
```

Outputs are written to `output/<slug>/`:
- `clip_01.mp4` ... `clip_0N.mp4` (1080x1920 H.264/AAC, normalized `-14 LUFS`, bold synced captions)
- `clip_01.ass` ... `clip_0N.ass` (editable subtitle tracks if polishing in CapCut / DaVinci)
- `publish_kit.json` (timestamps, hook scores, opening lines, suggested caption notes)

## Operational Rules
- Only process **approved campaign footage** per Vyro / Whop brief rules.
- Always polish the first 2–3 seconds (tight cut, visual pattern interrupt, caption check) before posting—raw automated dumps get throttled.
- Read and update [`MEMORY.md`](MEMORY.md) after every session.
