"""Vertical 9:16 FFmpeg rendering with VideoToolbox acceleration, jump-cuts & Pillow overlays."""

from __future__ import annotations

import platform
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Optional

from clipping_engine.brand import PLAIN, Brand, logo_spot
from clipping_engine.jumps import (
    compacted_duration,
    detect_speech_ranges,
    keep_min_duration,
    remap_segments_to_speech,
)
from clipping_engine.models import ClipCandidate, RenderedClip, TranscriptSegment, WordTiming
from clipping_engine.overlays import (
    CAPTION_TOP,
    build_caption_concat_script,
    has_pillow,
    render_hook_banner_png,
    render_vignette_png,
)
from clipping_engine.tracking import track_speaker

LAYOUTS = ("blur", "crop", "auto_speaker")

ASS_HEADER = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
WrapStyle: 0
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Default,Arial,74,&H00FFFFFF,&H0000FFFF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,2,2,80,80,420,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""


def _format_ass_time(seconds: float) -> str:
    clamped = max(0.0, seconds)
    hours = int(clamped // 3600)
    minutes = int((clamped % 3600) // 60)
    secs = int(clamped % 60)
    centis = int(round((clamped - int(clamped)) * 100))
    if centis == 100:
        secs += 1
        centis = 0
    return f"{hours}:{minutes:02d}:{secs:02d}.{centis:02d}"


def _escape_ass(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _relative_words(
    segments: list[TranscriptSegment],
    clip_start: float,
    clip_end: float,
    is_relative: bool = False,
) -> list[WordTiming]:
    words: list[WordTiming] = []
    for seg in segments:
        if not is_relative and (seg.end <= clip_start or seg.start >= clip_end):
            continue
        for w in seg.words:
            ws = w.start if is_relative else w.start - clip_start
            we = w.end if is_relative else w.end - clip_start
            dur = clip_end - clip_start if not is_relative else max(clip_end, we)
            if we <= 0.0 or ws >= dur:
                continue
            words.append(WordTiming(text=w.text, start=max(0.0, ws), end=min(dur, we)))
    return words


def build_ass_subtitles(
    segments: list[TranscriptSegment],
    clip_start: float,
    clip_end: float,
    words_per_chunk: int = 4,
    is_relative: bool = False,
) -> str:
    """Generate bold uppercase ASS subtitles aligned relative to clip_start."""
    words = _relative_words(segments, clip_start, clip_end, is_relative=is_relative)
    events: list[str] = []
    for idx in range(0, len(words), words_per_chunk):
        chunk = words[idx : idx + words_per_chunk]
        if not chunk:
            continue
        start_ts = _format_ass_time(chunk[0].start)
        end_ts = _format_ass_time(max(chunk[0].start + 0.25, chunk[-1].end))
        parts: list[str] = []
        for word in chunk:
            dur_cs = max(5, int(round((word.end - word.start) * 100)))
            parts.append(f"{{\\k{dur_cs}}}{_escape_ass(word.text.upper())}")
        events.append(f"Dialogue: 0,{start_ts},{end_ts},Default,,0,0,0,,{' '.join(parts)}")
    return ASS_HEADER + "\n".join(events) + ("\n" if events else "")


def has_subtitle_burn_support() -> bool:
    """Return True if local ffmpeg was compiled with libass/subtitles filter."""
    if shutil.which("ffmpeg") is None:
        return False
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-filters"],
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return " subtitles " in proc.stdout or " ass " in proc.stdout


def has_videotoolbox() -> bool:
    """Return True if macOS Apple Silicon h264_videotoolbox hardware encoder is available."""
    if platform.system() != "Darwin" or shutil.which("ffmpeg") is None:
        return False
    proc = subprocess.run(
        ["ffmpeg", "-hide_banner", "-encoders"],
        check=False,
        capture_output=True,
        encoding="utf-8",
        errors="replace",
    )
    return "h264_videotoolbox" in proc.stdout


def _video_encoder_args(prefer_hw: bool = True) -> tuple[list[str], str]:
    if prefer_hw and has_videotoolbox():
        return (
            [
                "-c:v",
                "h264_videotoolbox",
                "-profile:v",
                "high",
                "-q:v",
                "65",
                "-allow_sw",
                "1",
                "-realtime",
                "0",
                "-color_primaries",
                "bt709",
                "-color_trc",
                "bt709",
                "-colorspace",
                "bt709",
                "-pix_fmt",
                "yuv420p",
            ],
            "h264_videotoolbox",
        )
    return (
        [
            "-c:v",
            "libx264",
            "-preset",
            "fast",
            "-crf",
            "20",
            "-color_primaries",
            "bt709",
            "-color_trc",
            "bt709",
            "-colorspace",
            "bt709",
            "-pix_fmt",
            "yuv420p",
        ],
        "libx264",
    )


def _format_srt_time(seconds: float) -> str:
    clamped = max(0.0, seconds)
    hours = int(clamped // 3600)
    minutes = int((clamped % 3600) // 60)
    secs = int(clamped % 60)
    millis = int(round((clamped - int(clamped)) * 1000))
    if millis == 1000:
        secs += 1
        millis = 0
    return f"{hours:02d}:{minutes:02d}:{secs:02d},{millis:03d}"


def build_srt_subtitles(
    segments: list[TranscriptSegment],
    clip_start: float,
    clip_end: float,
    words_per_chunk: int = 4,
    is_relative: bool = False,
) -> str:
    """Generate clean SRT sidecar subtitles for CapCut / DaVinci Resolve."""
    words = _relative_words(segments, clip_start, clip_end, is_relative=is_relative)
    blocks: list[str] = []
    cue_idx = 1
    for idx in range(0, len(words), words_per_chunk):
        chunk = words[idx : idx + words_per_chunk]
        if not chunk:
            continue
        start_ts = _format_srt_time(chunk[0].start)
        end_ts = _format_srt_time(max(chunk[0].start + 0.25, chunk[-1].end))
        text = " ".join(w.text.upper() for w in chunk)
        blocks.append(f"{cue_idx}\n{start_ts} --> {end_ts}\n{text}\n")
        cue_idx += 1
    return "\n".join(blocks)


def _run_ffmpeg_encode(cmd: list[str], label: str) -> None:
    proc = subprocess.run(
        cmd, check=False, capture_output=True, encoding="utf-8", errors="replace"
    )
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg failed ({label}):\n{proc.stderr[-1200:]}")


def _zoom_expression(punch_zoom: bool, opening_punch: bool) -> str:
    """Return the zoom factor as an FFmpeg expression of t, or "" for no zoom."""
    zooms = []
    if opening_punch:
        # Push in to 1.08x over the first 1.5 s, then cut back.
        zooms.append("if(lt(t,1.5),1+0.08*t/1.5,1)")
    if punch_zoom:
        zooms.append("if(lt(mod(t,6),3),1,1.06)")
    return "*".join(zooms)


def render_clip(
    source_video: Path,
    candidate: ClipCandidate,
    segments: list[TranscriptSegment],
    output_dir: Path,
    layout: str = "blur",
    burn_captions: bool = True,
    has_audio: bool = True,
    jump_cuts: bool = True,
    hook_banner_text: Optional[str] = None,
    banner_duration: float = 3.2,
    punch_zoom: bool = False,
    prefer_hw: bool = True,
    opening_punch: bool = False,
    progress_bar: bool = False,
    vignette: bool = False,
    scene_cuts: Optional[list[float]] = None,
    min_duration: float = 0.0,
    brand: Brand = PLAIN,
) -> RenderedClip:
    """Render a mastered 1080x1920 H.264/AAC MP4 with optional jump-cuts & burned overlays.

    ``scene_cuts`` (source seconds) let auto_speaker jump with camera cuts. Jump-cuts never shorten
    the clip below ``min_duration``.
    """
    if shutil.which("ffmpeg") is None:
        raise RuntimeError("ffmpeg is required to render clips.")

    output_dir.mkdir(parents=True, exist_ok=True)
    stem = f"clip_{candidate.rank:02d}"
    ass_path = output_dir / f"{stem}.ass"
    srt_path = output_dir / f"{stem}.srt"
    mp4_path = output_dir / f"{stem}.mp4"

    # Step 1: Optional silence jump-cut detection & transcript timestamp compaction.
    use_jumps = jump_cuts and has_audio
    speech_ranges = (
        detect_speech_ranges(source_video, candidate.start, candidate.duration)
        if use_jumps
        else []
    )
    speech_ranges = keep_min_duration(speech_ranges, min_duration)
    did_jump = len(speech_ranges) > 1
    if did_jump:
        rel_segments = remap_segments_to_speech(
            segments, candidate.start, candidate.end, speech_ranges
        )
        final_duration = compacted_duration(speech_ranges)
    else:
        rel_segments = []
        final_duration = candidate.duration

    ass_content = build_ass_subtitles(
        rel_segments if did_jump else segments,
        0.0 if did_jump else candidate.start,
        final_duration if did_jump else candidate.end,
        is_relative=did_jump,
    )
    ass_path.write_text(ass_content, encoding="utf-8")
    srt_path.write_text(
        build_srt_subtitles(
            rel_segments if did_jump else segments,
            0.0 if did_jump else candidate.start,
            final_duration if did_jump else candidate.end,
            is_relative=did_jump,
        ),
        encoding="utf-8",
    )

    banner_label = hook_banner_text if hook_banner_text is not None else candidate.suggested_title
    # Pillow first, so captions look the same whether or not this ffmpeg has libass.
    use_pillow_caps = burn_captions and has_pillow()
    use_libass = (
        burn_captions
        and not use_pillow_caps
        and "Dialogue:" in ass_content
        and has_subtitle_burn_support()
    )
    use_pillow_banner = bool(banner_label.strip()) and has_pillow()

    enc_args, _enc_name = _video_encoder_args(prefer_hw=prefer_hw)
    speaker_x = (
        track_speaker(source_video, candidate.start, candidate.duration, scene_cuts or [])
        if layout == "auto_speaker"
        else None
    )

    with tempfile.TemporaryDirectory(prefix=f"clip_{stem}_") as tmp:
        tmp_dir = Path(tmp)
        banner_png = (
            render_hook_banner_png(banner_label, tmp_dir / "hook_banner.png", brand)
            if use_pillow_banner
            else None
        )
        cap_manifest = (
            build_caption_concat_script(
                segments=rel_segments if did_jump else segments,
                clip_duration=final_duration,
                work_dir=tmp_dir / "caps",
                words_per_chunk=3,
                is_relative=did_jump,
                clip_start=0.0 if did_jump else candidate.start,
                brand=brand,
            )
            if use_pillow_caps
            else None
        )

        inputs: list[str] = [
            "-ss",
            f"{candidate.start:.3f}",
            "-t",
            f"{candidate.duration:.3f}",
            "-i",
            str(source_video),
        ]
        vignette_idx: Optional[int] = None
        logo_idx: Optional[int] = None
        banner_idx: Optional[int] = None
        cap_idx: Optional[int] = None
        next_idx = 1

        if brand.logo and Path(brand.logo).is_file():
            inputs.extend(["-i", brand.logo])
            logo_idx = next_idx
            next_idx += 1
        if vignette and has_pillow():
            inputs.extend(["-i", str(render_vignette_png(tmp_dir / "vignette.png"))])
            vignette_idx = next_idx
            next_idx += 1
        if banner_png is not None:
            inputs.extend(["-i", str(banner_png)])
            banner_idx = next_idx
            next_idx += 1
        if cap_manifest is not None:
            inputs.extend(["-f", "concat", "-safe", "0", "-i", str(cap_manifest)])
            cap_idx = next_idx
            next_idx += 1

        fc_parts: list[str] = []
        source_v = ["[0:v]"] * max(1, len(speech_ranges))
        if speaker_x is not None:
            # Pan before the jump-cuts, while t is still the clip's own clock.
            split = ""
            if did_jump:
                source_v = [f"[spk{idx}]" for idx in range(len(speech_ranges))]
                split = f",split={len(speech_ranges)}"
            else:
                source_v = ["[spk]"]
            fc_parts.append(
                "[0:v]scale=1080:1920:force_original_aspect_ratio=increase,"
                f"crop=1080:1920:x='{speaker_x}':exact=1{split}{''.join(source_v)}"
            )
        if did_jump:
            v_labels: list[str] = []
            a_labels: list[str] = []
            for idx, rng in enumerate(speech_ranges):
                fc_parts.append(f"{source_v[idx]}trim=start={rng.start:.3f}:end={rng.end:.3f},setpts=PTS-STARTPTS[v{idx}]")
                v_labels.append(f"[v{idx}]")
                if has_audio:
                    fc_parts.append(f"[0:a]atrim=start={rng.start:.3f}:end={rng.end:.3f},asetpts=PTS-STARTPTS[a{idx}]")
                    a_labels.append(f"[a{idx}]")
            concat_in = "".join(
                f"{v_labels[i]}{a_labels[i]}" if has_audio else v_labels[i]
                for i in range(len(speech_ranges))
            )
            if has_audio:
                fc_parts.append(f"{concat_in}concat=n={len(speech_ranges)}:v=1:a=1[vcat][acat]")
                audio_src = "[acat]"
            else:
                fc_parts.append(f"{concat_in}concat=n={len(speech_ranges)}:v=1:a=0[vcat]")
                audio_src = None
            video_src = "[vcat]"
        else:
            video_src = source_v[0]
            audio_src = "[0:a]" if has_audio else None

        if layout in ("crop", "auto_speaker"):
            # After speaker panning this passes through; without a face it is the center crop.
            fc_parts.append(
                f"{video_src}scale=1080:1920:force_original_aspect_ratio=increase,"
                "crop=1080:1920,format=yuv420p[vbase]"
            )
        else:
            fc_parts.append(f"{video_src}split=2[bg][fg]")
            # Blur a quarter-size copy: it looks the same and renders about 4x faster.
            fc_parts.append(
                "[bg]scale=270:480:force_original_aspect_ratio=increase,"
                "crop=270:480,boxblur=6:6,scale=1080:1920[bgb]"
            )
            fc_parts.append("[fg]scale=1080:1920:force_original_aspect_ratio=decrease[fgs]")
            fc_parts.append("[bgb][fgs]overlay=(W-w)/2:(H-h)/2,format=yuv420p[vbase]")

        cur_v = "[vbase]"
        zoom = _zoom_expression(punch_zoom and layout != "blur", opening_punch)
        if zoom:
            # Scale every frame, then crop back: crop evaluates its own size only once, at the start.
            fc_parts.append(
                f"{cur_v}scale=w='2*trunc(540*{zoom})':h='2*trunc(960*{zoom})':eval=frame,"
                f"crop=1080:1920:x='540*{zoom}-540':y='960*{zoom}-960'[vzoom]"
            )
            cur_v = "[vzoom]"
        if vignette_idx is not None:
            fc_parts.append(f"{cur_v}[{vignette_idx}:v]overlay[vvig]")
            cur_v = "[vvig]"
        if logo_idx is not None:
            x, y = logo_spot(brand)
            fc_parts.append(f"{cur_v}[{logo_idx}:v]overlay={x}:{y}[vlogo]")
            cur_v = "[vlogo]"
        if use_libass:
            escaped_ass = str(ass_path.resolve()).replace("\\", "\\\\").replace(":", "\\:").replace("'", "\\'")
            fc_parts.append(f"{cur_v}subtitles=filename='{escaped_ass}'[vsub]")
            cur_v = "[vsub]"
        if cap_idx is not None:
            fc_parts.append(f"{cur_v}[{cap_idx}:v]overlay=0:{CAPTION_TOP}:eof_action=pass[vcap]")
            cur_v = "[vcap]"
        if banner_idx is not None:
            end_t = min(banner_duration, final_duration)
            fc_parts.append(f"{cur_v}[{banner_idx}:v]overlay=0:0:enable='between(t,0,{end_t:.2f})'[vban]")
            cur_v = "[vban]"
        if progress_bar:
            # Along the top edge, because TikTok and Reels cover the bottom with their own controls.
            fc_parts.append("color=c=0x38BDF8:s=1080x12:r=1[bar]")
            fc_parts.append(
                f"{cur_v}[bar]overlay=x='-w+w*t/{final_duration:.3f}':y=0:shortest=1[vbar]"
            )
            cur_v = "[vbar]"
        # FFmpeg 9 leaves these two color tags unset when only the encoder options ask for them, and
        # scaling can leave a pixel shape that is a hair off square.
        fc_parts.append(f"{cur_v}setsar=1,setparams=color_primaries=bt709:color_trc=bt709[vout]")
        cur_v = "[vout]"

        if audio_src is not None:
            fc_parts.append(
                f"{audio_src}highpass=f=80,acompressor=threshold=-18dB:ratio=3:attack=5:release=60,"
                "loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
            )

        filter_complex = ";".join(fc_parts)
        graph_args = ["-filter_complex", filter_complex]
        if len(filter_complex) > 20_000:
            # Windows caps a command at 32,767 characters, which a long moving pan can exceed.
            graph_file = tmp_dir / "graph.txt"
            graph_file.write_text(filter_complex, encoding="utf-8")
            graph_args = ["-/filter_complex", str(graph_file)]
        finish = ["-t", f"{final_duration:.3f}", "-movflags", "+faststart"]
        # Phone videos carry the place they were filmed. That must not end up in a public clip.
        finish += ["-map_metadata", "-1", "-map_chapters", "-1", str(mp4_path)]
        cmd = ["ffmpeg", "-y", *inputs, *graph_args, "-map", cur_v]
        if audio_src is not None:
            cmd.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"])
        else:
            cmd.append("-an")
        cmd.extend([*enc_args, *finish])

        try:
            _run_ffmpeg_encode(cmd, mp4_path.name)
        except RuntimeError:
            # Clean fallback to libx264 if VideoToolbox rejects a filter/format combo.
            if prefer_hw and _enc_name == "h264_videotoolbox":
                sw_args, _ = _video_encoder_args(prefer_hw=False)
                sw_cmd = ["ffmpeg", "-y", *inputs, *graph_args, "-map", cur_v]
                if audio_src is not None:
                    sw_cmd.extend(["-map", "[aout]", "-c:a", "aac", "-b:a", "192k"])
                else:
                    sw_cmd.append("-an")
                sw_cmd.extend([*sw_args, *finish])
                _run_ffmpeg_encode(sw_cmd, f"{mp4_path.name}-sw-fallback")
            else:
                raise

    return RenderedClip(
        rank=candidate.rank,
        video_path=str(mp4_path),
        subtitle_path=str(ass_path),
        start=candidate.start,
        end=candidate.end,
        duration=round(final_duration, 2),
        score=candidate.score,
        hook_text=candidate.hook_text,
        suggested_title=candidate.suggested_title,
        reasons=candidate.reasons,
        layout="crop" if layout == "auto_speaker" and speaker_x is None else layout,
    )
