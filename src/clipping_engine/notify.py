"""Notifications by category: a list in the Studio, and optional push to a phone through ntfy."""

from __future__ import annotations

import json
import secrets
import threading
import time
import urllib.request
from pathlib import Path
from typing import Any

CATEGORIES = {
    "campaign": "New campaigns",
    "budget": "Budgets and status",
    "clip": "Finished clips",
    "deadline": "Deadlines",
    "result": "Results to add",
}
_TAGS = {
    "campaign": "moneybag",
    "budget": "warning",
    "clip": "clapper",
    "deadline": "alarm_clock",
    "result": "bar_chart",
}
NTFY_URL = "https://ntfy.sh"
_KEEP = 100


class Notifier:
    """Stores notifications in work/, so the computer and the phone see the same list."""

    def __init__(self, path: Path, secret_topic: str = "") -> None:
        self.path = path
        self.secret_topic = secret_topic  # from the environment, so never written to disk
        self.failed_pushes = 0
        self.lock = threading.Lock()
        self.data: dict[str, Any] = {
            "items": [],
            "due": [],
            "next_id": 1,
            "muted": [],
            "min_rate": 1.0,
            "topic": "",
        }
        if path.is_file():
            try:
                self.data.update(json.loads(path.read_text(encoding="utf-8")))
            except ValueError:
                print(f"{path} was damaged, so the notification list starts fresh.")

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        text = json.dumps(self.data, indent=1, ensure_ascii=False)
        self.path.write_text(text, encoding="utf-8")

    def add(self, category: str, title: str, body: str, url: str = "", push: str = "") -> None:
        """Record a notification and push it to the phone, unless its category is switched off.

        ``push`` replaces the body on its way through ntfy.sh, for details that should stay here.
        """
        if category not in self.data["muted"]:
            self._deliver(category, title, body, url, push)

    def _deliver(self, category: str, title: str, body: str, url: str = "", push: str = "") -> None:
        with self.lock:
            item = {
                "id": self.data["next_id"],
                "category": category,
                "title": title,
                "body": body,
                "url": url,
                "at": time.time(),
                "read": False,
            }
            self.data["next_id"] += 1
            self.data["items"] = [item, *self.data["items"]][:_KEEP]
            self._save()
            topic = self.secret_topic or self.data["topic"]
        if topic:
            self._push(topic, {**item, "body": push or body})

    def _push(self, topic: str, item: dict[str, Any]) -> None:
        message = {
            "topic": topic,
            "title": item["title"],
            "message": item["body"] or item["title"],
            "tags": [_TAGS[item["category"]]],
        }
        if item["url"]:
            message["click"] = item["url"]
        request = urllib.request.Request(NTFY_URL, data=json.dumps(message).encode("utf-8"))
        try:
            urllib.request.urlopen(request, timeout=10).close()
        except OSError as exc:  # the notification is still in the Studio's list
            self.failed_pushes += 1
            print(f"Could not push to the phone: {exc}")

    def remind(self, at: float, category: str, title: str, body: str, url: str = "") -> None:
        """Schedule a notification for later. It survives a restart of the Studio."""
        with self.lock:
            self.data["due"].append([at, category, title, body, url])
            self._save()

    def forget(self, titles: set[str]) -> None:
        """Drop reminders that are no longer needed."""
        with self.lock:
            self.data["due"] = [r for r in self.data["due"] if r[2] not in titles]
            self._save()

    def send_due(self, now: float) -> None:
        """Send every reminder whose time has come."""
        with self.lock:
            ready = [r for r in self.data["due"] if r[0] <= now]
            if not ready:
                return
            self.data["due"] = [r for r in self.data["due"] if r[0] > now]
            self._save()
        for _at, category, title, body, url in ready:
            self.add(category, title, body, url)

    def change(self, wish: dict[str, Any]) -> None:
        """Apply settings from the Studio: read, muted, min_rate, phone. "test" sends one alert."""
        if wish.get("test"):
            self._deliver("clip", "Test alert", "Alerts are working.")
        with self.lock:
            if wish.get("read"):
                self.data["items"] = [{**item, "read": True} for item in self.data["items"]]
            if "muted" in wish:
                self.data["muted"] = [c for c in CATEGORIES if c in wish["muted"]]
            if "min_rate" in wish:
                self.data["min_rate"] = max(0.0, float(wish["min_rate"]))
            if "phone" in wish:
                # The random name is the only lock on an ntfy topic, so make it unguessable.
                topic = self.data["topic"] or f"clips-{secrets.token_hex(8)}"
                self.data["topic"] = topic if wish["phone"] else ""
            self._save()

    def view(self) -> dict[str, Any]:
        """Return what the Studio shows."""
        with self.lock:
            items = self.data["items"]
            return {
                "items": items,
                "unread": sum(1 for item in items if not item["read"]),
                "categories": CATEGORIES,
                "muted": self.data["muted"],
                "min_rate": self.data["min_rate"],
                "topic": self.data["topic"],
            }
