"""Active-speaker framing: find faces, work out who is talking, and pan the 9:16 crop smoothly."""

from __future__ import annotations

import hashlib
import importlib.util
import math
import subprocess
import urllib.request
from collections.abc import Iterator
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Optional

from clipping_engine.hooks import audio_energy

SAMPLE_FPS = 5
EMA_ALPHA = 0.15
# The EMA trails its target by about a second, so start each pan this many samples early.
_LEAD_SAMPLES = 3
# Evidence needed to change speaker. Going there and back costs twice, so a short "yeah" is ignored.
_SWITCH_COST = 2.0

_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/face_landmarker/"
    "face_landmarker/float16/1/face_landmarker.task"
)
_MODEL_SHA256 = "64184e229b263107bc2b804c6625db1341ff2bb731874b0bcc2fe6544e0bc9ff"
_MODEL_PATH = Path.home() / ".cache" / "clipping-engine" / "face_landmarker.task"


@dataclass(frozen=True)
class Face:
    """One face in 0-1 frame coordinates, and how much its mouth moved since the last sample."""

    cx: float
    size: float
    mouth_move: float


def face_backend() -> Optional[str]:
    """Return the detector auto_speaker will use, or None when it can only center-crop."""
    for name, module in (("mediapipe", "mediapipe"), ("OpenCV", "cv2")):
        if importlib.util.find_spec(module) is not None:
            return name
    return None


def _face_model() -> bytes:
    """Return mediapipe's face model, downloading it once on first use."""
    if _MODEL_PATH.is_file():
        data = _MODEL_PATH.read_bytes()
        if hashlib.sha256(data).hexdigest() == _MODEL_SHA256:
            return data
    print("Auto Speaker: downloading Google's face model once (3.8 MB)...")
    with urllib.request.urlopen(_MODEL_URL, timeout=30) as response:
        data = response.read()
    if hashlib.sha256(data).hexdigest() != _MODEL_SHA256:
        raise RuntimeError("the downloaded face model is incomplete or has changed")
    _MODEL_PATH.parent.mkdir(parents=True, exist_ok=True)
    _MODEL_PATH.write_bytes(data)
    return data


def _haar_scanner(min_neighbors: int) -> Callable[[Any], Any]:
    import cv2  # type: ignore[import-not-found]

    cascade = cv2.CascadeClassifier(cv2.data.haarcascades + "haarcascade_frontalface_default.xml")
    if cascade.empty():
        raise RuntimeError("OpenCV could not read its face cascade file")
    return lambda gray: cascade.detectMultiScale(
        gray, 1.1, min_neighbors, minSize=(gray.shape[0] // 14, gray.shape[0] // 14)
    )


def _mediapipe_faces(frames: Iterator[Any]) -> Iterator[list[Face]]:
    """Find faces with mediapipe and measure how far the lips open.

    mediapipe shrinks its input to 128 px, which loses the small faces of a wide podcast shot. So
    OpenCV proposes regions, and mediapipe confirms each one up close.
    """
    import cv2  # type: ignore[import-not-found]
    import mediapipe as mp  # type: ignore[import-not-found]
    import numpy as np

    scan = _haar_scanner(min_neighbors=4)
    options = mp.tasks.vision.FaceLandmarkerOptions(
        base_options=mp.tasks.BaseOptions(model_asset_buffer=_face_model()), num_faces=4
    )

    def look(rgb: Any, x: float, y: float, reach: float, found: list[tuple[float, ...]]) -> None:
        left, top = max(0, int(x - reach)), max(0, int(y - reach))
        crop = np.ascontiguousarray(rgb[top : int(y + reach), left : int(x + reach)])
        image = mp.Image(image_format=mp.ImageFormat.SRGB, data=crop)
        crop_h, crop_w = crop.shape[:2]
        for marks in landmarker.detect(image).face_landmarks:
            # Mesh points: 10 forehead, 152 chin, 234/454 cheeks, 13/14 inner lips.
            height = max(1.0, crop_h * abs(marks[152].y - marks[10].y))
            face_x = left + crop_w * (marks[234].x + marks[454].x) / 2
            face_y = top + crop_h * (marks[10].y + marks[152].y) / 2
            lips = crop_h * abs(marks[14].y - marks[13].y) / height
            if all(abs(face_x - other[0]) > 0.04 * rgb.shape[1] for other in found):
                found.append((face_x, face_y, height, lips))

    known: list[tuple[float, ...]] = []
    with mp.tasks.vision.FaceLandmarker.create_from_options(options) as landmarker:
        for count, rgb in enumerate(frames):
            frame_h, frame_w = rgb.shape[:2]
            found: list[tuple[float, ...]] = []
            # Re-checking known faces is cheap, so scan the whole frame only once a second or when
            # one of them is lost.
            for x, y, height, _lips in known:
                look(rgb, x, y, height, found)
            if count % SAMPLE_FPS == 0 or len(found) < max(1, len(known)):
                for x, y, w, h in scan(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY)):
                    if all(abs(x + w / 2 - other[0]) > 0.04 * frame_w for other in found):
                        look(rgb, x + w / 2, y + h / 2, w, found)
                look(rgb, frame_w / 2, frame_h / 2, frame_w, found)
            faces = []
            for x, _y, height, lips in found:
                before = min(known, key=lambda k: abs(k[0] - x), default=None)
                same = before is not None and abs(before[0] - x) <= 0.08 * frame_w
                faces.append(
                    Face(x / frame_w, height / frame_h, abs(lips - before[3]) if same else 0.0)
                )
            yield faces
            known = found


def _haar_faces(frames: Iterator[Any]) -> Iterator[list[Face]]:
    """Find faces with OpenCV alone and measure pixel change around the mouth."""
    import cv2  # type: ignore[import-not-found]

    scan = _haar_scanner(min_neighbors=6)
    before = None
    for rgb in frames:
        gray = cv2.GaussianBlur(cv2.cvtColor(rgb, cv2.COLOR_RGB2GRAY), (5, 5), 0)
        frame_h, frame_w = gray.shape
        faces = []
        for x, y, w, h in scan(gray):
            mouth = (slice(y + h * 13 // 20, y + h * 19 // 20), slice(x + w // 4, x + w * 3 // 4))
            # Compare the same pixels in both frames: the box itself jitters too much.
            move = 0.0 if before is None else float(cv2.absdiff(gray[mouth], before[mouth]).mean())
            faces.append(Face((x + w / 2) / frame_w, h / frame_h, move / 255))
        before = gray
        yield faces


def _sample_frames(video_path: Path, start: float, duration: float) -> Iterator[Any]:
    """Yield RGB frames at SAMPLE_FPS, one at a time so memory stays flat on 8 GB machines."""
    import numpy as np  # installed with either detector

    cmd = [
        "ffmpeg",
        "-v",
        "error",
        "-ss",
        f"{start:.3f}",
        "-t",
        f"{duration:.3f}",
        "-i",
        str(video_path),
        "-vf",
        f"fps={SAMPLE_FPS},scale=960:-2",
        "-an",
        "-c:v",
        "ppm",
        "-f",
        "image2pipe",
        "-",
    ]
    with subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as proc:
        assert proc.stdout is not None
        while proc.stdout.readline():  # "P6", then "width height", then the maximum value
            width, height = (int(n) for n in proc.stdout.readline().split())
            proc.stdout.readline()
            data = proc.stdout.read(width * height * 3)
            if len(data) < width * height * 3:
                return
            yield np.frombuffer(data, np.uint8).reshape(height, width, 3)


def _link_faces(frames: list[list[Face]]) -> list[dict[int, Face]]:
    """Join detections of the same person within one shot, by nearest horizontal position."""
    tracks: list[dict[int, Face]] = []
    for idx, faces in enumerate(frames):
        free = list(tracks)
        for face in sorted(faces, key=lambda f: -f.size):
            near = min(free, key=lambda t: abs(t[max(t)].cx - face.cx), default=None)
            if near is not None and abs(near[max(near)].cx - face.cx) <= 0.08:
                free.remove(near)
            else:
                near = {}
                tracks.append(near)
            near[idx] = face
    # One or two sightings are usually a false detection.
    return [t for t in tracks if len(t) >= 3]


def _loudness(energy: list[float], count: int) -> list[float]:
    """Scale dB to 0-1 per sample: 1 at the loud end of the clip, 0 from 25 dB below it."""
    if not energy:
        return [1.0] * count
    top = sorted(energy)[len(energy) * 9 // 10]
    levels = [min(1.0, max(0.0, 1 + (db - top) / 25)) for db in energy]
    # Movement seen at sample i happened during audio window i - 1.
    return ([0.0, *levels] + [levels[-1]] * count)[:count]


def _speaker_evidence(tracks: list[dict[int, Face]], loudness: list[float]) -> list[list[float]]:
    """Score every face at every sample: its share of mouth movement while someone is audible."""
    # Sample 0 has nothing to compare with: movement there is the camera cut, not speech.
    moves = [
        [t[idx].mouth_move * loud if idx and idx in t else 0.0 for t in tracks]
        for idx, loud in enumerate(loudness)
    ]
    typical = sum(map(sum, moves)) / len(moves) or 1.0
    sizes = [max(f.size for f in t.values()) for t in tracks]

    rows = []
    for idx, row in enumerate(moves):
        total = sum(row) + typical
        nearby = range(idx - SAMPLE_FPS, idx + SAMPLE_FPS + 1)
        rows.append(
            [
                # With no evidence either way, lean slightly toward the largest face.
                row[k] / total + 0.02 * sizes[k] / max(sizes)
                if any(i in t for i in nearby)
                else -0.5
                for k, t in enumerate(tracks)
            ]
        )
    return rows


def _pick_speakers(evidence: list[list[float]]) -> list[int]:
    """Choose one track per sample, following the evidence but paying _SWITCH_COST per change.

    Solving the whole shot at once (Viterbi) puts each switch where the new speaker starts.
    """
    best = evidence[0]
    history: list[list[int]] = []
    for row in evidence[1:]:
        leader = max(range(len(row)), key=best.__getitem__)
        came_from = [
            k if best[k] >= best[leader] - _SWITCH_COST else leader for k in range(len(row))
        ]
        best = [
            best[prev] - (_SWITCH_COST if prev != k else 0.0) + row[k]
            for k, prev in enumerate(came_from)
        ]
        history.append(came_from)
    choice = max(range(len(best)), key=best.__getitem__)
    path = [choice]
    for came_from in reversed(history):
        choice = came_from[choice]
        path.append(choice)
    return path[::-1]


def smooth_path(targets: list[float], dead_zone: float) -> list[float]:
    """Hold still through small head moves, then follow with an EMA so the camera never jitters."""
    held = smoothed = targets[0]
    path = []
    for idx in range(len(targets)):
        target = targets[min(idx + _LEAD_SAMPLES, len(targets) - 1)]
        if abs(target - held) > dead_zone:
            held = target
        smoothed += EMA_ALPHA * (held - smoothed)
        path.append(smoothed)
    return path


def speaker_path(
    frames: list[list[Face]],
    energy: list[float],
    cuts: list[float],
    crop_width: float,
    duration: float,
) -> list[tuple[float, float]]:
    """Return (time, crop center) keyframes in seconds and 0-1 frame widths.

    Each shot between scene cuts is solved separately, so the crop jumps with the camera cut
    instead of gliding across it.
    """
    loudness = _loudness(energy, len(frames))
    # First sample of each shot -> the time that shot starts.
    starts = {0: 0.0}
    for cut in cuts:
        if 0.1 < cut < duration - 0.1 and math.ceil(cut * SAMPLE_FPS) < len(frames):
            starts[math.ceil(cut * SAMPLE_FPS)] = cut - 0.01  # just before the cut's first frame
    bounds = [*sorted(starts), len(frames)]

    keys: list[tuple[float, float]] = []
    for first, last in zip(bounds, bounds[1:]):
        tracks = _link_faces(frames[first:last])
        if tracks:
            chosen = _pick_speakers(_speaker_evidence(tracks, loudness[first:last]))
            targets = []
            for idx, k in enumerate(chosen):
                seen = [i for i in tracks[k] if i <= idx] or [min(tracks[k])]
                targets.append(tracks[k][max(seen)].cx)
        else:
            targets = [0.5] * (last - first)
        low, high = crop_width / 2, 1 - crop_width / 2
        path = smooth_path([min(high, max(low, x)) for x in targets], dead_zone=crop_width * 0.1)

        end = starts[last] - 0.001 if last in starts else duration + 1.0
        keys.append((starts[first], path[0]))
        keys.extend((idx / SAMPLE_FPS, x) for idx, x in enumerate(path, start=first) if idx)
        keys.append((end, path[-1]))
    return keys


def crop_x_expression(keys: list[tuple[float, float]]) -> str:
    """Turn keyframes into a piecewise-linear x(t) for FFmpeg's crop filter.

    Built as a balanced if() tree, because FFmpeg refuses expressions nested about 100 deep.
    """
    points = [(round(t, 3), round(x, 4)) for t, x in keys]
    # Drop keys in the middle of a still stretch.
    points = [
        p
        for i, p in enumerate(points)
        if i in (0, len(points) - 1) or not points[i - 1][1] == p[1] == points[i + 1][1]
    ]

    def tree(low: int, high: int) -> str:
        if high - low > 1:
            mid = (low + high) // 2
            return f"if(lt(t,{points[mid][0]}),{tree(low, mid)},{tree(mid, high)})"
        (t0, x0), (t1, x1) = points[low], points[high]
        if x0 == x1 or t1 <= t0:
            return f"{x0}"
        return f"{x0}{(x1 - x0) / (t1 - t0):+.6f}*(t-{t0})"

    return f"({tree(0, len(points) - 1)})*iw-ow/2"


def _detect_faces(video_path: Path, start: float, duration: float) -> list[list[Face]]:
    """Return the faces in each sampled frame from the best working detector, or [] without one."""
    for module, detect in (("mediapipe", _mediapipe_faces), ("cv2", _haar_faces)):
        if importlib.util.find_spec(module) is None:
            continue
        try:
            return list(detect(_sample_frames(video_path, start, duration)))
        except Exception as exc:  # a broken install must not stop the render
            print(f"Auto Speaker: cannot use {module} ({exc}).")
    return []


def track_speaker(
    video_path: Path, start: float, duration: float, scene_cuts: list[float]
) -> Optional[str]:
    """Return a crop x expression that follows whoever is talking, or None to center-crop."""
    if face_backend() is None:
        return None
    first = next(_sample_frames(video_path, start, 0.5), None)
    if first is None:
        return None
    height, width = first.shape[:2]
    crop_width = (height * 9) / (width * 16)
    if crop_width >= 1.0:
        return None  # already 9:16 or narrower, nothing to pan
    frames = _detect_faces(video_path, start, duration)
    if not any(frames):
        return None
    energy = audio_energy(video_path, 1 / SAMPLE_FPS, start, duration)
    cuts = [cut - start for cut in scene_cuts]
    return crop_x_expression(speaker_path(frames, energy, cuts, crop_width, duration))
