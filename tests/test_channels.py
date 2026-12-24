"""Clients' YouTube channels and files: what is new, in which language, and what happens by itself."""

from __future__ import annotations

import json
import os
import shutil
import subprocess
import time
import urllib.error
from datetime import datetime, timedelta, timezone
from pathlib import Path

import pytest

from clipping_engine import channels, ingest, studio
from clipping_engine.brand import Brand, load_brands
from clipping_engine.channels import ChannelWatch, find_channel, latest_videos
from clipping_engine.ingest import LinkInfo, ingest_source, read_link
from clipping_engine.models import ClipCandidate, TranscriptSegment
from clipping_engine.overlays import has_pillow

CHANNEL = "UCabcdefghijklmnopqrstuv"
needs_media = pytest.mark.skipif(
    shutil.which("ffmpeg") is None or not has_pillow(), reason="ffmpeg or Pillow not installed"
)


def entry(video: str, title: str = "Episode", hours_ago: float = 48, kind: str = "watch?v=") -> str:
    """One video, shaped like in the real feed."""
    when = (datetime.now(timezone.utc) - timedelta(hours=hours_ago)).isoformat(timespec="seconds")
    return (
        f"<entry><id>yt:video:{video}</id><yt:videoId>{video}</yt:videoId><title>{title}</title>"
        f'<link rel="alternate" href="https://www.youtube.com/{kind}{video}"/><published>{when}</published></entry>'
    )


class YouTube:
    """Stands in for the channel feed. Nothing in these tests touches the internet."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, *entries: str) -> None:
        self.entries = list(entries)
        self.error: Exception | None = None
        self.asked = 0
        monkeypatch.setattr(channels, "fetch_page", self.fetch)

    def fetch(self, url: str) -> str:
        assert url == channels.FEED + CHANNEL
        self.asked += 1
        if self.error:
            raise self.error
        return "<feed><title>Nord</title>" + "".join(self.entries) + "</feed>"


# ---------------------------------------------------------------- language and links


@pytest.mark.parametrize(
    ("info", "language", "track"),
    [
        # As YouTube really answers: a German video, and an English one with dubbed versions.
        ({"language": "de", "automatic_captions": {"en": [], "de-orig": [], "de": []}}, None, "de-orig"),
        (
            {"language": "en-US", "subtitles": {"en": []}, "automatic_captions": {"de-orig": [], "en-orig": [], "en": []}},
            None,
            "en-orig",
        ),
        ({"language": "de", "subtitles": {"de-DE": []}, "automatic_captions": {}}, None, "de-DE"),
        ({"language": "de", "automatic_captions": {"en": []}}, None, ""),  # a translation is worse than nothing
        ({"language": None, "automatic_captions": {"en": [], "fr-orig": []}}, None, "fr-orig"),
        ({"language": None, "subtitles": {"live_chat": [], "es": []}}, None, "es"),
        ({"language": "de", "automatic_captions": {"fr": [], "de-orig": []}}, "fr", "fr"),
        ({}, None, ""),
    ],
)
def test_subtitles_match_what_is_spoken(info: dict, language, track: str) -> None:
    assert ingest._spoken_track(info, language) == track


def test_a_link_is_downloaded_with_its_own_subtitles(tmp_path: Path, monkeypatch) -> None:
    calls = []
    info = {"title": "Folge 12: Größe", "duration": 90, "language": "de", "automatic_captions": {"de-orig": []}}

    def yt_dlp(*args: str) -> str:
        calls.append(args)
        if "-J" in args:
            return json.dumps(info)
        video = tmp_path / "downloads" / "AbC_-123xyz.mp4"
        video.parent.mkdir(exist_ok=True)
        video.write_bytes(b"x")
        return f"{video}\n"

    monkeypatch.setattr(ingest, "_yt_dlp", yt_dlp)
    url = "https://www.youtube.com/watch?v=AbC_-123xyz"
    found = ingest_source(url, tmp_path)
    assert calls[1][calls[1].index("--sub-langs") + 1] == "de-orig"
    assert all(call[-2:] == ("--", url) for call in calls)  # a link can never become an option
    assert found.title == "Folge 12: Größe" and found.slug.endswith("-abc-123xyz")
    assert found.slug == ingest.slugify(found.slug)  # the Studio finds the folder by this name

    info.update(automatic_captions={}, live_status="was_live")
    ingest_source(url, tmp_path)
    assert "--sub-langs" not in calls[-1]
    info.update(live_status="is_live")
    with pytest.raises(RuntimeError, match="not over yet"):
        ingest_source(url, tmp_path)


def test_download_problems_are_explained_in_plain_words(monkeypatch) -> None:
    said = "WARNING: old\nERROR: [youtube] aaaaaaaaaaa: Private video. Sign in; please report this issue on https://x"
    monkeypatch.setattr(ingest.shutil, "which", lambda name: name)
    monkeypatch.setattr(ingest.subprocess, "run", lambda *a, **k: subprocess.CompletedProcess(a, 1, "", said))
    with pytest.raises(RuntimeError) as problem:
        read_link("https://www.youtube.com/watch?v=aaaaaaaaaaa")
    assert str(problem.value) == "Private video. Sign in"
    monkeypatch.setattr(ingest.shutil, "which", lambda name: None)
    with pytest.raises(RuntimeError, match="yt-dlp is missing"):
        read_link("https://www.youtube.com/watch?v=aaaaaaaaaaa")


# ---------------------------------------------------------------- the channel


def test_a_channel_is_found_by_link_or_name_but_only_on_youtube(monkeypatch) -> None:
    asked = []
    monkeypatch.setattr(channels, "channel_of", lambda link: asked.append(link) or CHANNEL)
    for text in (" @nord ", "youtube.com/@nord/videos", "https://youtu.be/abc", "https://m.youtube.com/@nord"):
        assert find_channel(text) == CHANNEL
    assert asked[0] == "https://www.youtube.com/@nord" and asked[1] == "https://youtube.com/@nord/videos"
    asked.clear()
    for text in ("https://evil.example/@nord", "https://youtube.com.evil.example/@x", "file:///etc/passwd", "nord"):
        with pytest.raises(ValueError, match="paste the link"):
            find_channel(text)
    assert asked == []

    def missing(link: str) -> str:
        raise RuntimeError("Unable to download API page: HTTP Error 404: Not Found")

    monkeypatch.setattr(channels, "channel_of", missing)
    with pytest.raises(ValueError, match="no YouTube channel"):
        find_channel("@nobody")


def test_the_feed_is_read_without_shorts(monkeypatch) -> None:
    YouTube(
        monkeypatch,
        entry("aaaaaaaaaaa", "Older", 72),
        entry("sssssssssss", "Short", 1, "shorts/"),
        entry("-bb_bbbbbbb", "Q &amp; A: &quot;Why?&quot;", 2),
    )
    newest, older = latest_videos(CHANNEL)
    assert (newest["id"], newest["title"], older["title"]) == ("-bb_bbbbbbb", 'Q & A: "Why?"', "Older")


def test_only_later_videos_are_new_and_youtube_is_asked_rarely(tmp_path: Path, monkeypatch) -> None:
    site = YouTube(monkeypatch, entry("oldoldoldol", hours_ago=90))
    watch = ChannelWatch(tmp_path / "channels.json")
    assert watch.new_videos("nord", CHANNEL) == []  # what is already there counts as old
    site.entries += [entry("newer000002", hours_ago=1), entry("newer000001", hours_ago=2)]
    assert watch.new_videos("nord", CHANNEL) == [] and site.asked == 1  # not again within 15 minutes

    def later() -> list[str]:
        watch.next_check.clear()
        return [video["id"] for video in watch.new_videos("nord", CHANNEL)]

    assert later() == ["newer000001", "newer000002"]  # oldest first
    watch.queued.add("newer000001")
    assert later() == ["newer000002"]
    watch.queued.clear()
    watch.finish("nord", "newer000002")
    watch = ChannelWatch(tmp_path / "channels.json")  # a restart remembers what is done, and looks at once
    assert [video["id"] for video in watch.new_videos("nord", CHANNEL)] == ["newer000001"]

    site.error = urllib.error.URLError("offline")
    with pytest.raises(OSError):
        later()
    assert watch.next_check["nord"] < time.time() + 120  # back online soon
    site.error = urllib.error.HTTPError(channels.FEED, 500, "Error", {}, None)
    with pytest.raises(OSError):
        later()
    assert watch.next_check["nord"] > time.time() + 600  # YouTube answered, so leave it alone
    site.error = None
    (tmp_path / "channels.json").write_text("{broken", encoding="utf-8")
    assert ChannelWatch(tmp_path / "channels.json").new_videos("nord", CHANNEL) == []  # no flood of old videos


# ---------------------------------------------------------------- the Studio


@pytest.fixture
def state(tmp_path: Path, monkeypatch) -> studio.StudioState:
    """A Studio with one client whose channel already has one video."""
    monkeypatch.setattr(channels, "channel_of", lambda link: CHANNEL)
    monkeypatch.setattr(studio, "has_mlx_whisper", lambda: False)
    monkeypatch.setattr(studio, "has_faster_whisper", lambda: False)
    found = studio.StudioState(tmp_path)
    found.site = YouTube(monkeypatch, entry("oldoldoldol"))
    found.save_client({"name": "Nord", "channel": "@nord", "per_video": 4, "never": "lawsuit, Berlin"})
    return found


def settle(state: studio.StudioState, rounds: int = 1) -> None:
    """Let the Studio look for new videos and wait until its jobs are over."""
    for _ in range(rounds):
        state.channels.next_check.clear()
        state.check_channels()
        for _ in range(200):
            if not any(job["status"] == "running" for job in state.jobs.values()) and not state.channels.queued:
                break
            time.sleep(0.02)
        else:
            raise AssertionError("jobs did not finish")


def link(**changes) -> LinkInfo:
    return LinkInfo(**{"title": "Episode 12", "seconds": 3600, "finished": True, "subtitles": "en-orig", **changes})


def alerts(state: studio.StudioState) -> list[str]:
    return [item["title"] for item in state.notifier.data["items"]]


def test_a_new_video_starts_once_with_the_clients_own_choices(state, monkeypatch) -> None:
    jobs = []
    monkeypatch.setattr(studio, "read_link", lambda url: link())

    def whole_job(say, source, count, campaign, client, slug=""):
        jobs.append((source, count, campaign, client))
        return {"source": str(state.work_dir / "downloads" / "newer000001.mp4")}

    monkeypatch.setattr(state, "whole_job", whole_job)
    state.change_settings({"campaign": "Vyro / Other", "client": "someone-else"})
    settle(state)
    assert jobs == []
    state.site.entries.append(entry("newer000001", "Episode 12"))
    settle(state, rounds=3)
    assert jobs == [("https://www.youtube.com/watch?v=newer000001", 4, None, "nord")]


def test_it_waits_for_streams_and_for_youtubes_subtitles(state, monkeypatch) -> None:
    now = {"info": link(finished=False)}
    done = []
    monkeypatch.setattr(studio, "read_link", lambda url: now["info"])
    monkeypatch.setattr(state, "whole_job", lambda *a, **k: done.append(a[1]) or {"source": "x"})
    state.site.entries = [entry("newer000001", "Premiere", hours_ago=1)]
    settle(state)
    assert state.facts()["working"] == ["Premiere for Nord: not over yet, so I look again later."]
    now["info"] = link(subtitles="")
    settle(state)
    (waiting,) = state.facts()["working"]
    assert waiting == "Premiere for Nord: waiting for YouTube to write the subtitles." and done == []
    now["info"] = link()
    settle(state, rounds=2)
    assert len(done) == 1 and state.facts()["working"] == [] and alerts(state) == []

    now["info"] = link(subtitles="")  # a day later there will not be any
    state.site.entries.append(entry("newer000002", hours_ago=30))
    settle(state)
    assert len(done) == 2


def test_failures_are_retried_quietly_and_then_reported_once(state, monkeypatch) -> None:
    tries = []

    def fail(url: str) -> LinkInfo:
        tries.append(url)
        raise RuntimeError("HTTP Error 403")

    monkeypatch.setattr(studio, "read_link", fail)
    state.site.entries.append(entry("newer000001", "Episode 12"))
    settle(state, rounds=2)
    assert len(tries) == 2 and alerts(state) == []
    settle(state, rounds=3)
    assert len(tries) == 3 and alerts(state) == ["Could not make clips from Episode 12 for Nord"]

    monkeypatch.setattr(studio, "read_link", lambda url: link(seconds=5 * 3600))
    state.site.entries.append(entry("newer000002", "Long stream"))
    settle(state, rounds=2)
    assert alerts(state)[0] == "Could not make clips from Long stream for Nord" and len(alerts(state)) == 2
    assert "4 hours" in state.notifier.data["items"][0]["body"]


def test_only_the_last_downloads_stay_on_the_disk(state) -> None:
    folder = state.work_dir / "downloads"
    folder.mkdir()
    (folder / "from-the-helper.mp4").write_bytes(b"x")
    for number in range(5):
        video = folder / f"video{number}.mp4"
        video.write_bytes(b"x")
        video.with_suffix(".en-orig.vtt").write_text("WEBVTT", encoding="utf-8")
        state._delete_old_downloads("nord", video.stem)
    names = sorted(path.name for path in folder.iterdir())
    kept = [f"video{n}{end}" for n in (2, 3, 4) for end in (".en-orig.vtt", ".mp4")]
    assert names == ["from-the-helper.mp4", *kept]  # other downloads are left alone


def test_a_client_is_saved_with_a_checked_channel(state, monkeypatch) -> None:
    nord = load_brands(state.root)["nord"]
    assert (nord.channel, nord.channel_id, nord.per_video) == ("@nord", CHANNEL, 4)
    assert (state.inbox_dir / "nord").is_dir()
    assert state.channels.view("nord")["newest"]["id"] == "oldoldoldol"

    asked = []
    monkeypatch.setattr(channels, "channel_of", lambda link: asked.append(link) or "")
    state.save_client({"name": "Nord", "highlight": "#112233", "channel_id": "UC" + "x" * 22})
    kept = load_brands(state.root)["nord"]
    assert (kept.highlight, kept.channel_id, asked) == ("#112233", CHANNEL, [])  # no new lookup, no forged id
    with pytest.raises(ValueError):
        state.save_client({"name": "Nord", "channel": "@typo"})
    assert load_brands(state.root)["nord"].channel == "@nord"
    state.save_client({"name": "Nord", "channel": ""})
    assert load_brands(state.root)["nord"].channel_id == ""


def test_unwanted_words_are_left_out_and_named() -> None:
    clips = [ClipCandidate(n, n * 10.0, n * 10.0 + 8, 9.0 - n, "Hook", [], f"Title {n}") for n in range(1, 5)]
    said = {1: "about the Lawsuits today", 2: "hello", 3: "in Berlin", 4: "a lawsuit again"}
    segments = [TranscriptSegment(n * 10.0, n * 10.0 + 8, text, []) for n, text in said.items()]
    found = {"candidates": clips, "segments": segments}
    good, note = studio._acceptable(found, Brand(never="lawsuit, berlin\n  "), 3)
    assert [(clip.rank, clip.suggested_title) for clip in good] == [(1, "Title 2")]
    assert note == "Left out 3 moments about berlin, lawsuit."
    good, note = studio._acceptable(found, Brand(), 3)
    assert len(good) == 3 and note == ""
    _good, note = studio._acceptable({**found, "segments": []}, Brand(never="lawsuit"), 3)
    assert "no captions" in note and "Listen" in note


def test_a_placeholder_title_never_becomes_a_banner() -> None:
    assert ClipCandidate(1, 0, 9, 0.0, "", [], "Clip 1").banner == ""
    assert ClipCandidate(1, 0, 9, 0.0, "Stop doing this", [], "Stop doing").banner == "Stop doing"


@needs_media
def test_a_file_from_a_client_becomes_clips_and_a_review_page(state) -> None:
    video = state.inbox_dir / "nord" / "final.mp4"
    subprocess.run(
        [
            *["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:d=50:r=10"],
            *["-f", "lavfi", "-i", "sine=frequency=300:duration=50", "-c:v", "libx264"],
            *["-preset", "ultrafast", "-c:a", "aac", "-shortest", str(video)],
        ],
        check=True,
    )
    video.with_suffix(".vtt").write_text(
        "WEBVTT\n\n00:00:00.500 --> 00:00:24.000\nStop making this secret mistake with money.\n\n"
        "00:00:24.500 --> 00:00:49.000\nThe lawsuit cost 5 million dollars?\n",
        encoding="utf-8",
    )
    state.change_settings({"burn_captions": False, "auto_clips": False})
    stale = state.work_dir / f"{studio._client_slug('nord', video)}.transcript.json"
    stale.write_text("[]", encoding="utf-8")
    os.utime(stale, (1, 1))  # left over from an older file with the same name
    state.check_inbox()
    assert state.jobs == {}  # it may still be copying
    state.check_inbox()
    for _ in range(600):
        if all(job["status"] != "running" for job in state.jobs.values()):
            break
        time.sleep(0.05)
    (job,) = state.jobs.values()
    assert job["status"] == "done", job["message"]

    (review,) = state.facts()["reviews"]
    assert (review["client"], review["title"], review["clips"]) == ("Nord", "final.mp4", 1)
    assert review["note"] == "Left out 1 moment about lawsuit."
    folder = state.output_dir / review["slug"]
    assert (folder / "review.zip").is_file() and review["slug"].startswith("nord-final-")
    assert alerts(state) == ["1 clip for Nord is ready"]
    state.check_inbox()
    state.check_inbox()
    assert len(state.jobs) == 1  # done is done

    assert state.review_page(review["slug"]) == folder / "review.zip"
    assert state.facts()["reviews"] == []  # sent, so it leaves the list
