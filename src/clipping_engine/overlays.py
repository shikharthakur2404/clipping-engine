"""Pure-Pillow RGBA hook banner and bold word-synced caption overlay generator.

Works on Homebrew ffmpeg builds without libass/drawtext by rendering crisp PNG layers
and referencing them through a timed FFmpeg concat demuxer stream.
"""

from __future__ import annotations

import io
import tempfile
import textwrap
from functools import lru_cache
from pathlib import Path
from typing import Optional, Sequence

from clipping_engine.brand import PLAIN, Brand, font_path, logo_spot
from clipping_engine.models import TranscriptSegment, WordTiming

FONT_CANDIDATES: tuple[str, ...] = (
    "/System/Library/Fonts/Supplemental/Arial Black.ttf",
    "/System/Library/Fonts/Supplemental/Arial Bold.ttf",
    "/System/Library/Fonts/Helvetica.ttc",
    "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    "C:/Windows/Fonts/ariblk.ttf",
)

WIDTH = 1080
HEIGHT = 1920
# Captions only ever touch this band (up to 4 lines), so draw and blend that, not the full frame.
CAPTION_TOP = 1300
CAPTION_HEIGHT = 380


def has_pillow() -> bool:
    """Return True if Pillow (PIL) is importable."""
    try:
        __import__("PIL.Image")
        __import__("PIL.ImageDraw")
        __import__("PIL.ImageFont")
    except ImportError:
        return False
    return True


@lru_cache
def _load_font(size: int, preferred: str = ""):
    from PIL import ImageFont  # type: ignore[import-not-found]

    for candidate in (preferred, *FONT_CANDIDATES) if preferred else FONT_CANDIDATES:
        path = Path(candidate)
        if path.is_file():
            try:
                return ImageFont.truetype(str(path), size=size)
            except OSError:
                continue
    return ImageFont.load_default()


def _fitting_font(texts: Sequence[str], size: int, max_width: int, font_file: str):
    """Load the font at ``size``, or smaller when the widest text would not fit."""
    font = _load_font(size, font_file)
    widest = max(font.getbbox(text)[2] for text in texts)
    return font if widest <= max_width else _load_font(int(size * max_width / widest), font_file)


def render_hook_banner_png(hook_text: str, out_path: Path, brand: Brand = PLAIN) -> Optional[Path]:
    """Render a high-contrast 1080x1920 transparent PNG with a top hook pill."""
    clean = " ".join(hook_text.strip().split())
    if not clean or not has_pillow():
        return None
    from PIL import Image, ImageColor, ImageDraw  # type: ignore[import-not-found]

    out_path.parent.mkdir(parents=True, exist_ok=True)
    img = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)

    wrapped = textwrap.wrap(clean.upper(), width=26)[:3]
    if not wrapped:
        return None

    pad_x, pad_y, gap = 46, 32, 16
    font = _fitting_font(wrapped, 54, WIDTH - 80 - pad_x * 2, font_path(brand))
    line_heights: list[int] = []
    line_widths: list[int] = []
    line_top_offsets: list[int] = []
    for line in wrapped:
        bbox = draw.textbbox((0, 0), line, font=font, stroke_width=3)
        line_widths.append(bbox[2] - bbox[0])
        line_heights.append(bbox[3] - bbox[1])
        line_top_offsets.append(bbox[1])

    box_w = min(WIDTH - 80, max(line_widths) + pad_x * 2)
    box_h = sum(line_heights) + gap * (len(wrapped) - 1) + pad_y * 2
    x0 = (WIDTH - box_w) // 2
    y0 = 155
    x1 = x0 + box_w
    y1 = y0 + box_h

    draw.rounded_rectangle(
        [x0, y0, x1, y1],
        radius=28,
        fill=(*ImageColor.getrgb(brand.box), 232),
        outline=brand.edge,
        width=5,
    )

    cur_y = y0 + pad_y
    for idx, line in enumerate(wrapped):
        lw = line_widths[idx]
        lh = line_heights[idx]
        lx = (WIDTH - lw) // 2
        draw_y = cur_y - line_top_offsets[idx]
        color = brand.highlight if idx == 0 else (255, 255, 255, 255)
        draw.text((lx, draw_y), line, font=font, fill=color, stroke_width=3, stroke_fill=(0, 0, 0, 255))
        cur_y += lh + gap

    img.save(out_path, format="PNG")
    return out_path


def render_vignette_png(out_path: Path) -> Path:
    """Render a soft corner shadow. Blending this costs about 1/20 of FFmpeg's vignette filter."""
    from PIL import Image  # type: ignore[import-not-found]

    distance = Image.radial_gradient("L").resize((WIDTH, HEIGHT))  # 0 in the center, 255 in corners
    shadow = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    shadow.putalpha(distance.point([max(0, (v - 150) * 2 // 3) for v in range(256)]))
    out_path.write_bytes(_png_bytes(shadow))
    return out_path


def _png_bytes(img) -> bytes:
    out = io.BytesIO()
    # These files live for one render, so favor speed over size.
    img.save(out, format="PNG", compress_level=1)
    return out.getvalue()


@lru_cache(maxsize=2048)
def _caption_png(
    tokens: tuple[str, ...], active_idx: int, highlight: str = PLAIN.highlight, font_file: str = ""
) -> bytes:
    """Draw one caption strip. Cached, so repeated phrases and re-renders are not drawn again."""
    from PIL import Image, ImageDraw  # type: ignore[import-not-found]

    img = Image.new("RGBA", (WIDTH, CAPTION_HEIGHT), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    max_line_w = WIDTH - 140
    font = _fitting_font(tokens, 66, max_line_w, font_file)

    space_w = draw.textbbox((0, 0), " ", font=font)[2]
    token_widths = [draw.textbbox((0, 0), tok, font=font)[2] for tok in tokens]

    # Wrap gracefully to max 2 lines if chunk exceeds safe mobile margin.
    lines: list[list[int]] = [[]]
    cur_w = 0
    for i, tw in enumerate(token_widths):
        add_w = tw + (space_w if lines[-1] else 0)
        if lines[-1] and cur_w + add_w > max_line_w:
            lines.append([i])
            cur_w = tw
        else:
            lines[-1].append(i)
            cur_w += add_w

    line_h = 84
    base_y = 1435 - CAPTION_TOP - ((len(lines) - 1) * line_h) // 2
    for line_i, idxs in enumerate(lines):
        lw = sum(token_widths[i] for i in idxs) + space_w * max(0, len(idxs) - 1)
        x = (WIDTH - lw) // 2
        y = base_y + line_i * line_h
        for i in idxs:
            color = highlight if i == active_idx else (255, 255, 255, 255)
            draw.text(
                (x, y),
                tokens[i],
                font=font,
                fill=color,
                stroke_width=8,
                stroke_fill=(0, 0, 0, 255),
            )
            x += token_widths[i] + space_w

    return _png_bytes(img)


def preview_banner(hook_text: str, brand: Brand) -> bytes:
    """Return the first frame's banner and logo as one transparent 1080x1920 PNG."""
    from PIL import Image  # type: ignore[import-not-found]

    frame = Image.new("RGBA", (WIDTH, HEIGHT), (0, 0, 0, 0))
    if brand.logo and Path(brand.logo).is_file():
        frame.alpha_composite(Image.open(brand.logo).convert("RGBA"), logo_spot(brand))
    with tempfile.TemporaryDirectory(prefix="banner_") as tmp:
        banner = render_hook_banner_png(hook_text, Path(tmp) / "banner.png", brand)
        if banner is not None:
            with Image.open(banner) as png:
                frame.alpha_composite(png)
    return _png_bytes(frame)


def render_style_preview(brand: Brand) -> bytes:
    """Return a small picture of a client's banner, logo and captions on a plain background."""
    from PIL import Image  # type: ignore[import-not-found]

    frame = Image.new("RGBA", (WIDTH, HEIGHT), "#5b6470")
    frame.alpha_composite(Image.open(io.BytesIO(preview_banner("Your hook goes here", brand))))
    words = _caption_png(("THIS", "WORD", "NOW"), 1, brand.highlight, font_path(brand))
    frame.alpha_composite(Image.open(io.BytesIO(words)), (0, CAPTION_TOP))
    return _png_bytes(frame.convert("RGB").resize((WIDTH // 2, HEIGHT // 2)))


def build_caption_concat_script(
    segments: list[TranscriptSegment],
    clip_duration: float,
    work_dir: Path,
    words_per_chunk: int = 3,
    is_relative: bool = True,
    clip_start: float = 0.0,
    brand: Brand = PLAIN,
) -> Optional[Path]:
    """Generate transparent PNG caption frames + an FFmpeg concat manifest.

    Segments must already be relative to clip start when ``is_relative=True``.
    """
    if not has_pillow() or clip_duration <= 0.1:
        return None
    from PIL import Image  # type: ignore[import-not-found]

    words: list[WordTiming] = []
    for seg in segments:
        for w in seg.words:
            ws = w.start if is_relative else w.start - clip_start
            we = w.end if is_relative else w.end - clip_start
            if we <= 0.0 or ws >= clip_duration:
                continue
            words.append(
                WordTiming(
                    text=w.text,
                    start=max(0.0, ws),
                    end=min(clip_duration, we),
                )
            )
    if not words:
        return None

    work_dir.mkdir(parents=True, exist_ok=True)
    blank_path = work_dir / "blank.png"
    blank_path.write_bytes(_png_bytes(Image.new("RGBA", (WIDTH, CAPTION_HEIGHT), (0, 0, 0, 0))))

    font_file = font_path(brand)
    entries: list[tuple[Path, float]] = []
    cursor = 0.0
    frame_idx = 0

    for chunk_start in range(0, len(words), words_per_chunk):
        chunk = words[chunk_start : chunk_start + words_per_chunk]
        if not chunk:
            continue
        tokens = tuple(w.text.upper() for w in chunk)
        if chunk[0].start > cursor + 0.04:
            entries.append((blank_path, round(chunk[0].start - cursor, 3)))
            cursor = chunk[0].start

        for active_i, word in enumerate(chunk):
            w_end = word.end if active_i == len(chunk) - 1 else max(word.end, chunk[active_i + 1].start)
            dur = max(0.06, min(clip_duration, w_end) - cursor)
            if dur <= 0.01:
                continue
            frame_path = work_dir / f"cap_{frame_idx:04d}.png"
            frame_path.write_bytes(_caption_png(tokens, active_i, brand.highlight, font_file))
            entries.append((frame_path, round(dur, 3)))
            cursor += dur
            frame_idx += 1

    if clip_duration > cursor + 0.02:
        entries.append((blank_path, round(clip_duration - cursor, 3)))
    if not entries:
        return None

    manifest_path = work_dir / "captions.ffconcat"
    lines = ["ffconcat version 1.0"]
    for img_path, dur in entries:
        safe = str(img_path.resolve()).replace("'", "'\\''")
        lines.append(f"file '{safe}'")
        lines.append(f"duration {dur:.3f}")
    # Repeat final frame per FFmpeg concat demuxer requirement.
    last_safe = str(entries[-1][0].resolve()).replace("'", "'\\''")
    lines.append(f"file '{last_safe}'")
    manifest_path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return manifest_path
