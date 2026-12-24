"""Speaker choice, camera smoothing and the FFmpeg crop expression, on made-up faces."""

from __future__ import annotations

import importlib.util
import math
import shutil
import subprocess
from pathlib import Path

import pytest

from clipping_engine import render, tracking
from clipping_engine.models import ClipCandidate
from clipping_engine.tracking import EMA_ALPHA, SAMPLE_FPS, Face

CROP = 9 / 16 * 9 / 16  # width of a 9:16 window inside a 16:9 frame
LOUD, SILENT = -15.0, -90.0


def _evaluate(expression: str, t: float, iw: int = 3413, ow: int = 1080) -> float:
    # Safe to eval: the text is arithmetic our own code just generated, and builtins are off.
    names = {
        "_if": lambda c, a, b: a if c else b,
        "lt": lambda a, b: a < b,
        "t": t,
        "iw": iw,
        "ow": ow,
    }
    return eval(expression.replace("if(", "_if("), {"__builtins__": {}}, names)


def _center(keys: list[tuple[float, float]], t: float) -> float:
    expression = tracking.crop_x_expression(keys)
    return (_evaluate(expression, t) + 1080 / 2) / 3413


def _two_people(seconds: float, talking) -> list[list[Face]]:
    """Left face at 0.25, right face at 0.75. talking(t) names who moves their mouth."""
    frames = []
    for i in range(int(seconds * SAMPLE_FPS)):
        who = talking(i / SAMPLE_FPS)
        wobble = 0.004 * math.sin(i)
        frames.append(
            [
                Face(0.25 + wobble, 0.2, 0.03 if who == "left" else 0.002),
                Face(0.75 - wobble, 0.2, 0.03 if who == "right" else 0.002),
            ]
        )
    return frames


def _path(frames: list[list[Face]], energy: list[float], cuts: tuple[float, ...] = ()):
    return tracking.speaker_path(frames, energy, list(cuts), CROP, len(frames) / SAMPLE_FPS)


def test_crop_follows_the_person_talking() -> None:
    frames = _two_people(20, lambda t: "left" if t < 10 else "right")
    keys = _path(frames, [LOUD] * len(frames))
    assert _center(keys, 5) == pytest.approx(0.25, abs=0.02)
    assert _center(keys, 15) == pytest.approx(0.75, abs=0.03)
    # The pan is under way when the new speaker starts, and never doubles back.
    assert 0.3 < _center(keys, 10.4) < 0.75
    pan = [_center(keys, 9 + i / 10) for i in range(60)]
    assert all(b >= a - 1e-6 for a, b in zip(pan, pan[1:]))


def test_short_interjections_and_silent_chewing_do_not_move_the_camera() -> None:
    interjection = _two_people(20, lambda t: "right" if 9 <= t < 9.8 else "left")
    keys = _path(interjection, [LOUD] * 100)
    assert max(_center(keys, t / 10) for t in range(200)) < 0.27

    # The right person moves their mouth for 6 s, but only while nobody is audible.
    chewing = _two_people(20, lambda t: "right" if 8 <= t < 14 else "left")
    energy = [SILENT if 7.8 <= i / SAMPLE_FPS < 14 else LOUD for i in range(100)]
    keys = _path(chewing, energy)
    assert max(_center(keys, t / 10) for t in range(200)) < 0.27


def test_camera_stays_still_through_head_wobble() -> None:
    frames = [[Face(0.6 + 0.02 * math.sin(i * 1.7), 0.3, 0.02)] for i in range(100)]
    keys = _path(frames, [LOUD] * 100)
    assert len({round(x, 3) for _t, x in keys}) == 1


def test_smoothing_is_an_ema_with_alpha_015() -> None:
    assert EMA_ALPHA == 0.15 and SAMPLE_FPS == 5
    path = tracking.smooth_path([0.2] * 10 + [0.8] * 20, dead_zone=0.03)
    start = 10 - tracking._LEAD_SAMPLES
    assert path[start - 1] == 0.2
    for n in range(1, 15):
        assert path[start + n - 1] == pytest.approx(0.8 - 0.6 * (1 - EMA_ALPHA) ** n)


def test_crop_jumps_with_a_camera_cut_instead_of_gliding() -> None:
    frames = [[Face(0.3, 0.3, 0.02)]] * 25 + [[Face(0.7, 0.3, 0.02)]] * 25
    keys = _path(frames, [LOUD] * 50, cuts=(5.033,))
    assert _center(keys, 5.0) == pytest.approx(0.3, abs=0.001)
    assert _center(keys, 5.033) == pytest.approx(0.7, abs=0.001)


def test_false_detections_and_empty_shots_fall_back_to_the_center() -> None:
    flicker = [[Face(0.9, 0.1, 0.5)] if i in (3, 11) else [] for i in range(30)]
    keys = _path(flicker, [LOUD] * 30)
    assert {round(x, 3) for _t, x in keys} == {0.5}


def test_crop_never_leaves_the_frame() -> None:
    frames = [[Face(0.02 if i < 25 else 0.99, 0.3, 0.02)] for i in range(50)]
    keys = _path(frames, [], cuts=(5.0,))
    assert min(x for _t, x in keys) == pytest.approx(CROP / 2)
    assert max(x for _t, x in keys) == pytest.approx(1 - CROP / 2)
    expression = tracking.crop_x_expression(keys)
    assert all(-1 <= _evaluate(expression, t / 10) <= 3413 - 1080 + 1 for t in range(110))


def test_expression_matches_its_keyframes() -> None:
    keys = [(0.0, 0.3), (1.0, 0.3), (2.0, 0.3), (3.0, 0.6), (4.0, 0.45), (9.0, 0.45)]
    for t, expected in ((0.0, 0.3), (1.7, 0.3), (2.5, 0.45), (3.0, 0.6), (3.5, 0.525), (8.0, 0.45)):
        assert _center(keys, t) == pytest.approx(expected, abs=0.001)


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_a_three_minute_moving_pan_renders(tmp_path: Path, monkeypatch: pytest.MonkeyPatch) -> None:
    source = tmp_path / "wide.mp4"
    make = ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=s=320x180:d=1:r=5", str(source)]
    subprocess.run(make, check=True)
    keys = [(i / SAMPLE_FPS, 0.5 + 0.2 * math.sin(i / 3)) for i in range(900)]
    expression = tracking.crop_x_expression(keys)
    assert len(expression) > 32_767  # longer than a whole Windows command may be
    monkeypatch.setattr(render, "track_speaker", lambda *args: expression)
    clip = ClipCandidate(1, 0.0, 1.0, 0.0, "", [], "")
    out = render.render_clip(source, clip, [], tmp_path, layout="auto_speaker", has_audio=False)
    assert Path(out.video_path).stat().st_size > 1000


def test_without_a_detector_it_center_crops(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(importlib.util, "find_spec", lambda name: None)
    assert tracking.face_backend() is None
    assert tracking.track_speaker(Path("unused.mp4"), 0.0, 10.0, []) is None


def test_a_broken_mediapipe_falls_through_to_opencv(
    monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    def broken(frames):
        raise RuntimeError("missing library")
        yield

    def opencv(frames):
        for _frame in frames:
            yield [Face(0.4, 0.2, 0.0)]

    monkeypatch.setattr(importlib.util, "find_spec", lambda name: object())
    monkeypatch.setattr(tracking, "_sample_frames", lambda *a: iter(["frame"] * 3))
    monkeypatch.setattr(tracking, "_mediapipe_faces", broken)
    monkeypatch.setattr(tracking, "_haar_faces", opencv)
    assert tracking._detect_faces(Path("x.mp4"), 0.0, 1.0) == [[Face(0.4, 0.2, 0.0)]] * 3
    assert "cannot use mediapipe (missing library)" in capsys.readouterr().out


def test_an_incomplete_face_model_is_rejected(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    partial = tmp_path / "partial.task"
    partial.write_bytes(b"half a model")
    target = tmp_path / "cache" / "face.task"
    monkeypatch.setattr(tracking, "_MODEL_PATH", target)
    monkeypatch.setattr(tracking, "_MODEL_URL", partial.as_uri())
    with pytest.raises(RuntimeError, match="incomplete"):
        tracking._face_model()
    assert not target.exists()
