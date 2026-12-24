"""Watch the YouTube channels of clients and name the videos that are new."""

from __future__ import annotations

import html
import json
import re
import threading
import time
import urllib.error
from datetime import datetime
from pathlib import Path
from typing import Any, Optional
from urllib.parse import urlparse

from clipping_engine.board import fetch_page
from clipping_engine.ingest import channel_of

FEED = "https://www.youtube.com/feeds/videos.xml?channel_id="
WATCH = "https://www.youtube.com/watch?v="
CHECK_SEC = 900  # YouTube lets its feed be cached for 15 minutes, so asking more often is pointless
OFFLINE_RETRY_SEC = 60
SUBTITLE_WAIT_SEC = 86_400  # YouTube writes its automatic subtitles some time after the upload
MAX_TRIES = 3
KEEP_DOWNLOADS = 3

_HOSTS = {"youtube.com", "www.youtube.com", "m.youtube.com", "youtu.be"}
_FIELDS = {
    "id": re.compile(r"<yt:videoId>([\w-]{11})</yt:videoId>"),
    "link": re.compile(r'<link rel="alternate" href="([^"]+)"'),
    "title": re.compile(r"<title>(.*?)</title>", re.S),
    "published": re.compile(r"<published>([^<]+)</published>"),
}


def find_channel(text: str) -> str:
    """Return the id of the channel behind a link or an @name. Raises ValueError or RuntimeError."""
    link = text.strip()
    if link.startswith("@"):
        link = "https://www.youtube.com/" + link
    elif "://" not in link:
        link = "https://" + link
    if urlparse(link).netloc.lower() not in _HOSTS:
        raise ValueError("paste the link of a YouTube channel, like https://www.youtube.com/@name")
    try:
        channel_id = channel_of(link)
    except RuntimeError as exc:
        if "404" not in str(exc):
            raise
        channel_id = ""
    if not re.fullmatch(r"UC[\w-]{22}", channel_id):
        raise ValueError("there is no YouTube channel behind that link")
    return channel_id


def latest_videos(channel_id: str) -> list[dict[str, str]]:
    """Return a channel's newest videos without Shorts, newest first. Raises OSError when offline."""
    videos = []
    for entry in fetch_page(FEED + channel_id).split("<entry>")[1:]:
        found = {name: pattern.search(entry) for name, pattern in _FIELDS.items()}
        video = {name: html.unescape(match[1]).strip() if match else "" for name, match in found.items()}
        if video["id"] and "/shorts/" not in video["link"]:
            videos.append(video)
    return sorted(videos, key=lambda video: video["published"], reverse=True)


class ChannelWatch:
    """Remembers for every client which videos were already there or are done."""

    def __init__(self, path: Path) -> None:
        self.path = path
        self.lock = threading.Lock()
        self.next_check: dict[str, float] = {}
        self.queued: set[str] = set()
        self.waiting: dict[str, str] = {}  # video id -> what it is waiting for
        self.state: dict[str, dict[str, Any]] = {}
        if path.is_file():
            try:
                self.state = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                print(f"{path} was damaged. The videos that are on the channels now count as old.")

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        copy = self.path.with_suffix(".tmp")
        copy.write_text(json.dumps(self.state, indent=1, ensure_ascii=False), encoding="utf-8")
        copy.replace(self.path)

    def start(self, client: str, channel_id: str) -> None:
        """Begin with a channel. Everything that is already on it counts as old."""
        videos = latest_videos(channel_id)
        with self.lock:
            self.state[client] = {
                "channel": channel_id,
                "seen": [video["id"] for video in videos],
                "tries": {},
                "newest": videos[0] if videos else None,
                "checked": time.time(),
                "downloads": [],
            }
            self.next_check[client] = time.time() + CHECK_SEC
            self._save()

    def new_videos(self, client: str, channel_id: str) -> list[dict[str, str]]:
        """Return the videos to start on now, oldest first. Most calls answer without asking YouTube."""
        if time.time() < self.next_check.get(client, 0):
            return []
        try:
            if self.state.get(client, {}).get("channel") != channel_id:
                self.start(client, channel_id)
                return []
            videos = latest_videos(channel_id)
        except urllib.error.HTTPError:  # YouTube answered, so do not hammer it
            self.next_check[client] = time.time() + CHECK_SEC
            raise
        except OSError:
            self.next_check[client] = time.time() + OFFLINE_RETRY_SEC
            raise
        with self.lock:
            mine = self.state[client]
            mine["checked"] = time.time()
            mine["newest"] = videos[0] if videos else mine["newest"]
            self.next_check[client] = time.time() + CHECK_SEC
            self._save()
            known = {*mine["seen"], *self.queued}
        return [video for video in reversed(videos) if video["id"] not in known]

    def finish(self, client: str, video_id: str) -> None:
        """Never start on this video again."""
        with self.lock:
            mine = self.state[client]
            mine["seen"] = [*mine["seen"], video_id][-500:]
            mine["tries"].pop(video_id, None)
            self.waiting.pop(video_id, None)
            self._save()

    def give_up(self, client: str, video_id: str) -> bool:
        """Count a failed try. Returns True when it was the last one."""
        with self.lock:
            tries = self.state[client]["tries"]
            tries[video_id] = tries.get(video_id, 0) + 1
            self._save()
            return tries[video_id] >= MAX_TRIES

    def subtitles_may_come(self, video: dict[str, str]) -> bool:
        """Say whether a video is so new that YouTube may still be writing its subtitles."""
        return time.time() - datetime.fromisoformat(video["published"]).timestamp() < SUBTITLE_WAIT_SEC

    def outdated_downloads(self, client: str, newest: str) -> list[str]:
        """Remember the name of a downloaded video and return the older ones that may go."""
        with self.lock:
            mine = self.state[client]
            kept = [name for name in mine["downloads"] if name != newest] + [newest]
            mine["downloads"] = kept[-KEEP_DOWNLOADS:]
            self._save()
        return kept[:-KEEP_DOWNLOADS]

    def view(self, client: str) -> Optional[dict[str, Any]]:
        """Return what the Settings page shows about a client's channel."""
        mine = self.state.get(client)
        return {"checked": mine["checked"], "newest": mine["newest"]} if mine else None
