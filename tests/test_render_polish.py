"""Zooms, overlays, panning and color tags, checked by measuring pixels in real renders."""

from __future__ import annotations

import base64
import io
import shutil
import subprocess
from pathlib import Path

import pytest

from clipping_engine import overlays, render, tracking
from clipping_engine.brand import CORNERS, logo_spot, save_brand
from clipping_engine.ingest import probe_video
from clipping_engine.models import ClipCandidate, TranscriptSegment, WordTiming
from clipping_engine.scenes import detect_scene_cuts

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
needs_pillow = pytest.mark.skipif(not overlays.has_pillow(), reason="Pillow not installed")


def _make(
    path: Path, video: str, seconds: float, audio: str = "sine=frequency=300", *extra: str
) -> Path:
    cmd = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", video, "-f", "lavfi", "-i", audio]
    cmd += [
        "-t",
        str(seconds),
        "-c:v",
        "libx264",
        "-preset",
        "ultrafast",
        "-c:a",
        "aac",
        *extra,
        str(path),
    ]
    subprocess.run(cmd, check=True)
    return path


def _render(source: Path, seconds: float, out: Path, segments=(), **options):
    candidate = ClipCandidate(1, 0.0, seconds, 0.0, "", [], "")
    return render.render_clip(
        source, candidate, list(segments), out, **{"layout": "crop", **options}
    )


def _row(mp4: str, t: float, y: int) -> list[tuple[int, int, int]]:
    """Return one row of RGB pixels from the frame at time t."""
    cmd = ["ffmpeg", "-v", "error", "-ss", str(t), "-i", mp4, "-frames:v", "1"]
    cmd += ["-vf", f"crop=1080:2:0:{y}", "-pix_fmt", "rgb24", "-f", "rawvideo", "-"]
    raw = subprocess.run(cmd, capture_output=True, check=True).stdout
    return [(raw[i], raw[i + 1], raw[i + 2]) for i in range(0, 1080 * 3, 3)]


def _border(mp4: str, t: float) -> int:
    """Width in pixels of the white border on the left: 40 means no zoom."""
    return sum(1 for r, _g, _b in _row(mp4, t, 960)[:200] if r > 150)


@pytest.fixture(scope="module")
def test_card(tmp_path_factory: pytest.TempPathFactory) -> Path:
    card = "color=c=0x404040:s=1080x1920:r=10,drawbox=w=iw:h=ih:c=white:t=40"
    return _make(tmp_path_factory.mktemp("card") / "card.mp4", card, 7)


@needs_ffmpeg
def test_opening_punch_pushes_in_then_cuts_back(test_card: Path, tmp_path: Path) -> None:
    clip = _render(test_card, 3.0, tmp_path, opening_punch=True)
    assert _border(clip.video_path, 0) == pytest.approx(40, abs=2)
    assert _border(clip.video_path, 0.7) == pytest.approx(21, abs=3)
    assert _border(clip.video_path, 1.4) == pytest.approx(3, abs=2)
    assert _border(clip.video_path, 2.0) == pytest.approx(40, abs=2)


@needs_ffmpeg
def test_punch_zoom_really_alternates(test_card: Path, tmp_path: Path) -> None:
    clip = _render(test_card, 7.0, tmp_path, punch_zoom=True)
    assert [round(_border(clip.video_path, t), -1) for t in (1, 4, 6.5)] == [40, 10, 40]


@needs_ffmpeg
@needs_pillow
def test_progress_bar_grows_and_vignette_darkens_only_the_corners(
    test_card: Path, tmp_path: Path
) -> None:
    plain = _render(test_card, 4.0, tmp_path / "plain", progress_bar=False, vignette=False)
    clip = _render(test_card, 4.0, tmp_path / "vig", progress_bar=True, vignette=True)

    def bar(t: float) -> int:
        return sum(1 for r, _g, b in _row(clip.video_path, t, 4) if r < 110 and b > 180)

    assert bar(0) < 20
    assert bar(2) == pytest.approx(540, abs=40)
    assert bar(3.8) == pytest.approx(1026, abs=40)
    plain_center = _row(plain.video_path, 2, 960)[540][0]
    corner, center = _row(clip.video_path, 2, 60)[60][0], _row(clip.video_path, 2, 960)[540][0]
    assert center == pytest.approx(plain_center, abs=3)
    assert corner < center - 10


@needs_ffmpeg
def test_auto_speaker_pans_on_the_source_clock_through_jump_cuts(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    # Red, green and blue thirds. Audio is silent from 2 to 4 s, so jump-cuts remove that part.
    thirds = "color=red:s=106x180:r=15[a];color=green:s=108x180:r=15[b];color=blue:s=106x180:r=15[c];[a][b][c]hstack=3"
    tone = "aevalsrc='if(between(t,2,4),0,0.3*sin(2*PI*300*t))':s=16000"
    source = _make(tmp_path / "thirds.mp4", thirds, 8, tone)
    keys = [(0.0, 0.17), (4.989, 0.17), (4.99, 0.83), (9.0, 0.83)]  # the camera cuts at 5 s
    monkeypatch.setattr(render, "track_speaker", lambda *args: tracking.crop_x_expression(keys))
    clip = _render(source, 8.0, tmp_path / "out", layout="auto_speaker", opening_punch=True)
    assert clip.layout == "auto_speaker"
    removed = 8.0 - clip.duration
    assert 1.5 < removed < 2.0

    def color(t: float) -> str:
        r, _g, b = _row(clip.video_path, t, 960)[540]
        return "red" if r > 150 else "blue" if b > 150 else "other"

    cut = 5.0 - removed
    assert [color(t) for t in (0.5, cut - 0.15, cut + 0.15, clip.duration - 0.3)] == [
        "red",
        "red",
        "blue",
        "blue",
    ]


@needs_ffmpeg
def test_auto_speaker_without_a_face_reports_the_center_crop(
    test_card: Path, tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(render, "track_speaker", lambda *args: None)
    clip = _render(test_card, 2.0, tmp_path, layout="auto_speaker")
    assert clip.layout == "crop"
    assert _border(clip.video_path, 1) == pytest.approx(40, abs=2)


@needs_ffmpeg
@pytest.mark.parametrize("layout", ["blur", "crop"])
def test_output_has_square_pixels_and_all_bt709_tags(tmp_path: Path, layout: str) -> None:
    source = _make(tmp_path / "hd.mp4", "testsrc2=s=1280x720:r=15", 2)
    clip = _render(source, 2.0, tmp_path / "out", layout=layout)
    fields = "width,height,sample_aspect_ratio,pix_fmt,color_space,color_transfer,color_primaries"
    cmd = ["ffprobe", "-v", "error", "-select_streams", "v", "-show_entries", f"stream={fields}"]
    out = subprocess.run(
        [*cmd, "-of", "csv=p=0", clip.video_path], capture_output=True, encoding="utf-8"
    )
    assert out.stdout.strip() == "1080,1920,1:1,yuv420p,bt709,bt709,bt709"


@needs_ffmpeg
@needs_pillow
@pytest.mark.parametrize("corner", list(CORNERS))
def test_client_look_is_burned_into_the_whole_clip(tmp_path: Path, corner: str) -> None:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (330, 104), "#ff00ff").save(out, format="PNG")
    logo = "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
    look = {"name": "Nord", "corner": corner, "box": "#00a000", "logo_file": logo}
    brand = save_brand(tmp_path, look)
    gray = _make(tmp_path / "gray.mp4", "color=c=0x404040:s=320x180:r=10", 5)
    clip = _render(gray, 5, tmp_path / "out", hook_banner_text="Hi", brand=brand)

    x, y = logo_spot(brand)
    for t in (0.5, 4.5):
        red, green, blue = _row(clip.video_path, t, y + 50)[x + 165]
        assert red > 200 and green < 60 and blue > 200
    red, green, blue = _row(clip.video_path, 0.5, 175)[540]  # the banner, above its text
    assert green > 120 and red < 60 and blue < 60


@needs_ffmpeg
def test_clips_do_not_reveal_where_a_phone_video_was_filmed(tmp_path: Path) -> None:
    place = ["-metadata", "location=+49.5982+011.0037/", "-metadata", "title=Private title"]
    source = _make(tmp_path / "phone.mp4", "color=c=navy:s=320x180:r=10", 4, "sine=f=300", *place)

    def tags(path) -> str:
        cmd = ["ffprobe", "-v", "error", "-show_entries", "format_tags:stream_tags", "-of", "json", str(path)]
        return subprocess.run(cmd, capture_output=True, text=True, check=True).stdout

    assert "49.5982" in tags(source) and "Private title" in tags(source)
    clean = tags(_render(source, 4, tmp_path / "out").video_path)
    assert "49.5982" not in clean and "Private title" not in clean


@needs_ffmpeg
@pytest.mark.parametrize(
    "playlist",
    [
        "#EXTM3U\n#EXT-X-TARGETDURATION:3\n#EXTINF:3,\nreal.ts\n#EXT-X-ENDLIST\n",
        "ffconcat version 1.0\nfile real.ts\n",  # FFmpeg itself opens this one, whatever its name is
    ],
)
def test_a_playlist_dressed_up_as_a_video_is_refused(tmp_path: Path, playlist: str) -> None:
    _make(tmp_path / "real.ts", "color=c=navy:s=320x180:r=10", 3)
    fake = tmp_path / "campaign.mp4"
    fake.write_text(playlist, encoding="utf-8")
    with pytest.raises((RuntimeError, subprocess.CalledProcessError)):
        probe_video(fake)
    assert probe_video(tmp_path / "real.ts").duration == pytest.approx(3, abs=0.3)


def test_videotoolbox_settings_are_preserved(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(render, "has_videotoolbox", lambda: True)
    args, name = render._video_encoder_args()
    joined = " ".join(args)
    assert name == "h264_videotoolbox"
    assert "-c:v h264_videotoolbox" in joined and "-q:v 65" in joined
    assert "-color_primaries bt709 -color_trc bt709 -colorspace bt709" in joined


@needs_ffmpeg
def test_emoji_and_umlauts_in_a_video_title_do_not_crash(tmp_path: Path) -> None:
    title = "title=\U0001f525 Die Wahrheit über 5.000 € ❤️"
    source = _make(
        tmp_path / "emoji.mp4", "color=navy:s=320x180:r=10", 2, "sine", "-metadata", title
    )
    assert probe_video(source).has_audio
    assert detect_scene_cuts(source) == []
    assert Path(_render(source, 2.0, tmp_path / "out").video_path).is_file()


@needs_pillow
def test_repeated_caption_words_are_drawn_once(tmp_path: Path) -> None:
    words = [
        WordTiming(w, i * 0.4, i * 0.4 + 0.4) for i, w in enumerate(["you", "know", "what"] * 4)
    ]
    segment = TranscriptSegment(0.0, 4.8, "", words)
    overlays._caption_png.cache_clear()
    overlays.build_caption_concat_script([segment], 5.0, tmp_path / "first")
    info = overlays._caption_png.cache_info()
    assert (info.misses, info.hits) == (3, 9)
    overlays.build_caption_concat_script([segment], 5.0, tmp_path / "second")
    assert overlays._caption_png.cache_info().misses == 3


@needs_pillow
@pytest.mark.parametrize(
    "tokens", [("A",), ("EXTRAORDINARILY", "COMPLICATED", "RESPONSIBILITIES", "GYPSIES")]
)
def test_caption_strip_is_tall_enough_for_every_line(tokens: tuple[str, ...]) -> None:
    from PIL import Image

    strip = Image.open(io.BytesIO(overlays._caption_png(tokens, 0)))
    assert strip.size == (1080, overlays.CAPTION_HEIGHT)
    _left, top, _right, bottom = strip.getchannel("A").getbbox()
    assert top > 0 and bottom < overlays.CAPTION_HEIGHT
