"""What was posted where: the check before posting, and the results the hook scorer learns from."""

from __future__ import annotations

import json
import re
import secrets
import threading
import time
from pathlib import Path
from typing import Any, Optional

from clipping_engine.compliance import AD_LABEL, GERMAN_AD_LABEL, Campaign
from clipping_engine.feedback import MIN_CLIPS, learn_hook_weights, load_metrics, save_hook_weights
from clipping_engine.hooks import HOOK_TAGS
from clipping_engine.sheets import METRIC_COLUMNS, save_row

PLATFORMS = ("TikTok", "Instagram", "YouTube", "X")


def same_moment(a: dict[str, Any], b: dict[str, Any]) -> bool:
    """True when two clips share at least half of the shorter one."""
    if a["source"] != b["source"]:
        return False
    shared = min(a["end"], b["end"]) - max(a["start"], b["start"])
    return shared >= 0.5 * min(a["end"] - a["start"], b["end"] - b["start"])


def check_post(
    clip: dict[str, Any],
    platform: str,
    text: str,
    campaign: Optional[Campaign],
    offer: Optional[dict[str, Any]],
    earlier: list[dict[str, Any]],
    german: bool = False,
) -> list[dict[str, Any]]:
    """List what would get this post rejected or unpaid. Each line has ``ok`` and ``text``.

    ``offer`` is the campaign's entry on the live board, if it is known there. ``german`` asks for
    a German ad label.
    """
    lines: list[tuple[bool, str]] = []
    report = clip.get("compliance") or {"checks": []}
    for check in report["checks"]:
        if not check["ok"]:
            lines.append((False, f"The video fails a check: {check['name']}, {check['detail']}."))

    if campaign is not None:
        words = text.lower()
        if (GERMAN_AD_LABEL if german else AD_LABEL).match(text):
            lines.append((True, "The text starts with the ad label."))
        elif german:
            lines.append((False, "Start the text with Anzeige or Werbung. In German, #ad is not enough."))
        else:
            lines.append((False, "Start the text with #ad. Posts without a clear ad label get rejected."))
            words += " #ad"  # asked for once is enough
        handles = re.findall(r"@[\w.]+\w", campaign.credit_note)
        missing = [w for w in (*campaign.required_hashtags, *handles) if w.lower() not in words]
        if missing:
            lines.append((False, f"The campaign also wants: {' '.join(missing)}"))
        elif campaign.required_hashtags or handles:
            lines.append((True, "All required hashtags and handles are there."))
        if any("stopped accepting" in warning for warning in campaign.warnings):
            lines.append((False, "This campaign has stopped, so the post would earn nothing."))

    if offer is not None:
        if offer["platforms"] and platform not in offer["platforms"]:
            lines.append((False, f"This campaign does not pay on {platform}, only on {', '.join(offer['platforms'])}."))
        elif offer["platforms"]:
            lines.append((True, f"This campaign pays on {platform}."))
        if offer["by_country"]:
            lines.append((False, "It pays only for viewers in some countries. Check that yours count."))

    used = [post for post in earlier if same_moment(clip, post)]
    name = campaign.name if campaign else ""
    again = next((post for post in used if post["platform"] == platform), None)
    other = next((post for post in used if post["campaign"] and post["campaign"] != name), None)
    if again is not None:
        day = time.strftime("%d %b", time.localtime(again["at"]))
        lines.append((False, f"You already posted this moment on {platform} on {day}. Use another one."))
    elif other is not None and name:
        lines.append((False, f"You already used this moment for {other['campaign']}. Reused clips are rejected."))
    else:
        lines.append((True, "You have not posted this moment here before."))
    return [{"ok": ok, "text": line} for ok, line in lines]


class Ledger:
    """Remembers posted clips, and writes their results to data/metrics.csv."""

    def __init__(self, root: Path) -> None:
        self.path = root / "work" / "posted.json"
        self.metrics_csv = root / "data" / "metrics.csv"
        self.weights_path = root / "data" / "hook_weights.json"
        self.lock = threading.Lock()
        self.posts: list[dict[str, Any]] = []
        if self.path.is_file():
            try:
                self.posts = json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError:
                kept = self.path.with_suffix(".damaged")
                self.path.replace(kept)
                print(f"The list of posts was damaged. It is kept as {kept} and starts fresh.")

    def _save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        copy = self.path.with_suffix(".tmp")
        copy.write_text(json.dumps(self.posts, indent=1, ensure_ascii=False), encoding="utf-8")
        copy.replace(self.path)

    def add(self, clip: dict[str, Any], platform: str, campaign: str) -> dict[str, Any]:
        """Record that a clip went live."""
        if platform not in PLATFORMS:
            raise ValueError(f"unknown platform {platform[:40]}")
        post = {
            "id": secrets.token_hex(4),
            "at": time.time(),
            "platform": platform,
            "campaign": campaign,
            "title": clip["suggested_title"],
            "source": clip["source"],
            "start": clip["start"],
            "end": clip["end"],
            "hooks": [tag for tag in clip.get("reasons", []) if tag in HOOK_TAGS],
            "post_url": "",
            "views": None,
            "payout_usd": None,
        }
        with self.lock:
            self.posts.insert(0, post)
            self._save()
        return post

    def remove(self, post_id: str) -> dict[str, Any]:
        """Forget a post that was logged by mistake. Posts with results stay, like in metrics.csv."""
        with self.lock:
            post = next((p for p in self.posts if p["id"] == post_id and p["views"] is None), None)
            if post is None:
                raise ValueError("only a post without results can be removed")
            self.posts.remove(post)
            self._save()
        return post

    def save_result(self, post_id: str, post_url: str, views: int, payout_usd: float) -> None:
        """Store a post's numbers, copy them to metrics.csv and learn from all results so far."""
        if views < 0 or payout_usd < 0:
            raise ValueError("views and payout cannot be negative")
        with self.lock:
            post = next((p for p in self.posts if p["id"] == post_id), None)
            if post is None:
                raise ValueError("that post is not in the list")
            save_row(
                self.metrics_csv,
                {
                    "week": time.strftime("%G-W%V", time.localtime(post["at"])),
                    "platform": post["platform"],
                    "campaign": post["campaign"],
                    "clip_title": post["title"],
                    "post_url": post_url,
                    "views": str(views),
                    "payout_usd": f"{payout_usd:.2f}",
                    "hook_type": ";".join(post["hooks"]),
                    "notes": f"studio-{post_id}",
                },
                key="notes",
                columns=METRIC_COLUMNS,
            )
            post.update(post_url=post_url, views=views, payout_usd=payout_usd)
            self._save()
            clips, _warnings = load_metrics(self.metrics_csv)
            save_hook_weights(learn_hook_weights(clips), len(clips), self.weights_path)

    def view(self) -> dict[str, Any]:
        """Return everything the Results page shows. Totals include rows typed into the CSV."""
        clips, warnings = load_metrics(self.metrics_csv)
        earned = sum(c.payout_usd for c in clips)
        return {
            "posts": self.posts,
            "clips": len(clips),
            "views": sum(c.views for c in clips),
            "earned": round(earned, 2),
            "per_clip": round(earned / len(clips), 2) if clips else 0.0,
            "hooks": [vars(r) for r in learn_hook_weights(clips) if r.clips >= MIN_CLIPS],
            "warnings": warnings,
        }
