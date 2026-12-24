"""Audio excitement scoring, clip length limits, learned weights and the optional Ollama pass."""

from __future__ import annotations

import json
import shutil
import subprocess
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from clipping_engine import hooks
from clipping_engine.models import ClipCandidate, TranscriptSegment, VideoMetadata

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")


def _candidates(count: int) -> list[ClipCandidate]:
    return [
        ClipCandidate(
            n, n * 30.0, n * 30.0 + 25, 10.0 - n, f"opening {n}", ["open_question"], f"t{n}"
        )
        for n in range(1, count + 1)
    ]


def test_spikes_are_bursts_not_speech_after_a_pause() -> None:
    speech = [-26.0, -24.0, -25.0, -27.0] * 5
    energy = speech + [-90.0] * 6 + speech + [-9.0, -8.0, -10.0] + speech
    assert hooks.find_audio_spikes(energy) == [(20 + 6 + 20) * 0.5]
    assert hooks.find_audio_spikes(speech) == []
    assert hooks.find_audio_spikes([-90.0] * 40) == []


@needs_ffmpeg
def test_audio_energy_measures_a_real_burst(tmp_path: Path) -> None:
    wav = tmp_path / "burst.wav"
    tone = "if(between(t,6,7),0.8,0.1)*sin(2*PI*220*t)"
    subprocess.run(
        ["ffmpeg", "-v", "error", "-f", "lavfi", "-i", f"aevalsrc='{tone}':s=16000:d=10", str(wav)],
        check=True,
    )
    energy = hooks.audio_energy(wav)
    assert len(energy) == 20
    assert hooks.find_audio_spikes(energy) == [6.0]
    assert len(hooks.audio_energy(wav, window_sec=0.2, start=5.0, duration=2.0)) == 10


def test_audio_spike_lifts_an_otherwise_equal_clip() -> None:
    text = "We sat down and talked about the plan for the week."
    segments = [TranscriptSegment(i * 30.0, i * 30.0 + 29.0, text) for i in range(3)]
    quiet = hooks.rank_clip_candidates(segments, 95.0, top_n=3)
    loud = hooks.rank_clip_candidates(segments, 95.0, top_n=3, audio_spikes=[65.0, 72.0])
    assert quiet[0].start < 1.0
    assert loud[0].start > 59.0
    assert "audio_spike" in loud[0].reasons
    assert loud[0].score == pytest.approx(quiet[0].score + 1.8)


def test_learned_weights_scale_only_their_own_tag() -> None:
    question = "Do you want to sit here with me today?"
    base, tags = hooks.score_opening_hook(question)
    boosted, _ = hooks.score_opening_hook(question, {"open_question": 1.5})
    unrelated, _ = hooks.score_opening_hook(question, {"value_number": 0.5})
    assert "open_question" in tags
    assert boosted == pytest.approx(base + 1.8 * 0.5)
    assert unrelated == base
    assert set(tags) <= set(hooks.HOOK_TAGS)


def test_clip_windows_never_leave_the_requested_length() -> None:
    segments = [
        TranscriptSegment(0.0, 90.0, "One very long sentence without any break."),
        TranscriptSegment(90.0, 107.0, "A short one that ends early."),
        TranscriptSegment(
            107.0, 160.0, "Then another long sentence that would overflow the limit."
        ),
    ]
    clips = hooks.rank_clip_candidates(
        segments, 200.0, min_clip_sec=20.0, max_clip_sec=45.0, top_n=5
    )
    assert clips
    assert all(20.0 <= c.duration <= 45.0 for c in clips)


def test_no_transcript_falls_back_to_windows_inside_the_brief() -> None:
    meta = VideoMetadata("x.mp4", 600.0, 1920, 1080, 30.0, has_audio=False)
    clips = hooks.select_clips(
        Path("x.mp4"), meta, [], [], top_n=3, min_clip_sec=40.0, max_clip_sec=60.0
    )
    assert [c.duration for c in clips] == [40.0, 40.0, 40.0]


class _FakeOllama:
    """Stands in for a local Ollama server and records what it was asked."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, models: list[str], content: str) -> None:
        self.requests: list[dict] = []
        outer = self

        class Handler(BaseHTTPRequestHandler):
            def log_message(self, *args) -> None:
                return

            def _reply(self, payload: dict) -> None:
                raw = json.dumps(payload).encode()
                self.send_response(200)
                self.send_header("Content-Length", str(len(raw)))
                self.end_headers()
                self.wfile.write(raw)

            def do_GET(self) -> None:  # noqa: N802
                self._reply({"models": [{"name": m} for m in models]})

            def do_POST(self) -> None:  # noqa: N802
                body = self.rfile.read(int(self.headers["Content-Length"]))
                outer.requests.append(json.loads(body))
                self._reply({"message": {"content": content}})

        self.server = HTTPServer(("127.0.0.1", 0), Handler)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        monkeypatch.setattr(hooks, "OLLAMA_URL", f"http://127.0.0.1:{self.server.server_port}")


def test_ollama_reorders_and_frees_its_memory(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeOllama(monkeypatch, ["qwen2.5:3b"], '{"1": 3, "2": 9, "3": 3}')
    ranked = hooks.rerank_with_ollama(_candidates(3))
    # Clip 2 wins; 1 and 3 tie, so they keep their original order.
    assert [c.hook_text for c in ranked] == ["opening 2", "opening 1", "opening 3"]
    assert [c.rank for c in ranked] == [1, 2, 3]
    assert all("ollama_rerank" in c.reasons for c in ranked)
    request = fake.requests[0]
    assert request["model"] == "qwen2.5:3b"
    assert request["keep_alive"] == 0
    assert request["format"]["required"] == ["1", "2", "3"]


@pytest.mark.parametrize("content", ["not json", '{"1": 5}', '{"1": 5, "2": null, "3": 1}', "[]"])
def test_bad_ollama_replies_keep_the_deterministic_order(
    monkeypatch: pytest.MonkeyPatch, content: str
) -> None:
    _FakeOllama(monkeypatch, ["qwen2.5:3b"], content)
    assert hooks.rerank_with_ollama(_candidates(3)) == _candidates(3)


def test_ollama_is_skipped_without_the_model_or_the_server(monkeypatch: pytest.MonkeyPatch) -> None:
    fake = _FakeOllama(monkeypatch, ["llama3:8b"], "{}")
    assert hooks.rerank_with_ollama(_candidates(3)) == _candidates(3)
    assert fake.requests == []
    fake.server.shutdown()
    fake.server.server_close()
    assert not hooks.has_ollama_model()
    assert hooks.rerank_with_ollama(_candidates(3)) == _candidates(3)


def test_only_the_top_twelve_reach_ollama(monkeypatch: pytest.MonkeyPatch) -> None:
    seen: list[int] = []

    def fake_rerank(candidates: list[ClipCandidate]) -> list[ClipCandidate]:
        seen.append(len(candidates))
        return candidates

    monkeypatch.setattr(hooks, "rerank_with_ollama", fake_rerank)
    segments = [
        TranscriptSegment(i * 30.0, i * 30.0 + 29.0, "We sat down and talked about the plan.")
        for i in range(20)
    ]
    meta = VideoMetadata("x.mp4", 600.0, 1920, 1080, 30.0, has_audio=False)
    clips = hooks.select_clips(Path("x.mp4"), meta, segments, [], top_n=3, use_ollama=True)
    assert seen == [12]
    assert len(clips) == 3
