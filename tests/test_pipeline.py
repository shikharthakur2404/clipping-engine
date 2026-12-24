"""Unit and end-to-end smoke tests for clipping-engine v0.2."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from clipping_engine.cli import main as cli_main
from clipping_engine.compliance import audit_rendered_clip
from clipping_engine.hooks import rank_clip_candidates, score_opening_hook
from clipping_engine.ingest import is_url, slugify
from clipping_engine.jumps import TimeRange, parse_silences, remap_segments_to_speech
from clipping_engine.models import TranscriptSegment, WordTiming
from clipping_engine.overlays import build_caption_concat_script, has_pillow, render_hook_banner_png
from clipping_engine.render import build_ass_subtitles
from clipping_engine.transcribe import parse_subtitle_file, parse_timestamp


def test_slugify_and_is_url() -> None:
    assert slugify("MrBeast $1,000,000 Challenge!") == "mrbeast-1-000-000-challenge"
    assert slugify("   ") == "clip-source"
    assert is_url("https://www.youtube.com/watch?v=abc123")
    assert not is_url("/Users/demo/video.mp4")


def test_parse_timestamp_and_rolling_vtt(tmp_path: Path) -> None:
    assert parse_timestamp("00:01:02.500") == 62.5
    assert parse_timestamp("02:10,250") == 130.25

    vtt = tmp_path / "sample.vtt"
    vtt.write_text(
        "WEBVTT\n\n"
        "00:00:00.000 --> 00:00:03.000\n"
        "Nobody tells you this secret\n\n"
        "00:00:03.000 --> 00:00:06.000\n"
        "Nobody tells you this secret about making 1000 dollars.\n",
        encoding="utf-8",
    )
    segs = parse_subtitle_file(vtt)
    assert len(segs) == 2
    assert segs[0].text == "Nobody tells you this secret"
    assert segs[1].text == "about making 1000 dollars."
    assert len(segs[0].words) == 5


def test_hook_scoring_and_ranking() -> None:
    strong_score, strong_tags = score_opening_hook(
        "Why you are making a brutal mistake with $5,000 every year?"
    )
    weak_score, _ = score_opening_hook("um yeah so we just sat down and talked.")
    assert strong_score > weak_score
    assert "open_question" in strong_tags
    assert "value_number" in strong_tags

    segments = [
        TranscriptSegment(0.0, 12.0, "So yeah today we are sitting around talking quietly."),
        TranscriptSegment(12.0, 26.0, "And just waiting for lunch to arrive soon."),
        TranscriptSegment(30.0, 45.0, "Stop doing this secret mistake that costs creators $10,000?"),
        TranscriptSegment(45.0, 62.0, "Here is the exact three step truth nobody shares online."),
    ]
    ranked = rank_clip_candidates(
        segments=segments,
        video_duration=65.0,
        scene_cuts=[30.1, 38.0, 46.0, 54.0],
        min_clip_sec=20.0,
        max_clip_sec=50.0,
        top_n=2,
    )
    assert len(ranked) >= 1
    assert ranked[0].start >= 29.5
    assert ranked[0].score > weak_score


def test_silence_parsing_and_timestamp_remap() -> None:
    stderr = (
        "[silencedetect @ 0x0] silence_start: 2.0\n"
        "[silencedetect @ 0x0] silence_end: 4.0 | silence_duration: 2.0\n"
    )
    sils = parse_silences(stderr, total_duration=10.0)
    assert len(sils) == 1 and sils[0].start == 2.0 and sils[0].end == 4.0

    seg = TranscriptSegment(
        start=4.0,
        end=6.0,
        text="Boom hook",
        words=[WordTiming("Boom", 4.0, 5.0), WordTiming("hook", 5.0, 6.0)],
    )
    remapped = remap_segments_to_speech(
        [seg],
        clip_start=0.0,
        clip_end=10.0,
        speech_ranges=[TimeRange(0.0, 2.0), TimeRange(4.0, 8.0)],
    )
    assert len(remapped) == 1
    assert remapped[0].start == 2.0
    assert remapped[0].end == 4.0


def test_ass_and_pillow_overlays(tmp_path: Path) -> None:
    seg = TranscriptSegment(
        start=10.0,
        end=12.0,
        text="Secret trick works",
        words=[
            WordTiming("Secret", 10.0, 10.6),
            WordTiming("trick", 10.6, 11.2),
            WordTiming("works", 11.2, 12.0),
        ],
    )
    ass = build_ass_subtitles([seg], clip_start=10.0, clip_end=12.0)
    assert "[V4+ Styles]" in ass
    assert "SECRET" in ass and "WORKS" in ass

    if has_pillow():
        banner = render_hook_banner_png("Stop making this $5k mistake", tmp_path / "b.png")
        assert banner is not None and banner.is_file() and banner.stat().st_size > 1000
        manifest = build_caption_concat_script(
            [seg], clip_duration=2.0, work_dir=tmp_path / "caps", is_relative=False, clip_start=10.0
        )
        assert manifest is not None and manifest.is_file()
        assert "ffconcat version 1.0" in manifest.read_text(encoding="utf-8")


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_end_to_end_v02_videotoolbox_and_compliance(tmp_path: Path) -> None:
    source = tmp_path / "demo_campaign.mp4"
    vtt = tmp_path / "demo_campaign.vtt"
    out_dir = tmp_path / "out"

    subprocess.run(
        [
            "ffmpeg",
            "-y",
            "-f",
            "lavfi",
            "-i",
            "color=c=navy:s=640x360:d=22:r=24",
            "-f",
            "lavfi",
            "-i",
            "sine=frequency=440:duration=22",
            "-c:v",
            "libx264",
            "-preset",
            "ultrafast",
            "-c:a",
            "aac",
            "-shortest",
            str(source),
        ],
        check=True,
        capture_output=True,
    )
    vtt.write_text(
        "WEBVTT\n\n"
        "00:00:00.000 --> 00:00:09.000\n"
        "Stop doing this secret mistake before posting your first viral clip.\n\n"
        "00:00:09.000 --> 00:00:20.000\n"
        "This simple three step hook strategy doubled views in 24 hours.\n",
        encoding="utf-8",
    )

    rc = cli_main(
        [
            "run",
            str(source),
            "--subtitles",
            str(vtt),
            "--top-n",
            "1",
            "--min-sec",
            "15",
            "--max-sec",
            "22",
            "--layout",
            "crop",
            "--punch-zoom",
            "--skip-scenes",
            "--workdir",
            str(tmp_path / "workroot"),
            "--output",
            str(out_dir),
        ]
    )
    assert rc == 0
    clip_mp4 = out_dir / "clip_01.mp4"
    assert clip_mp4.is_file() and clip_mp4.stat().st_size > 1000
    comp = audit_rendered_clip(clip_mp4, min_sec=10.0, max_sec=30.0)
    assert comp.passed
    payload = json.loads((out_dir / "publish_kit.json").read_text(encoding="utf-8"))
    assert payload["rendered_clips"][0]["compliance"]["passed"] is True
