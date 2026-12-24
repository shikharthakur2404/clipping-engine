"""Live list of paid clipping campaigns, read from Content Rewards' public Discover pages."""

from __future__ import annotations

import gzip
import html
import json
import re
import threading
import time
import urllib.error
import urllib.request
from dataclasses import asdict, dataclass
from pathlib import Path
from typing import Any, Optional

from clipping_engine import __version__
from clipping_engine.compliance import MIN_POOL_PCT, Campaign, load_campaigns
from clipping_engine.notify import Notifier
from clipping_engine.sheets import save_row

# robots.txt allows these pages and the site's terms do not forbid automated reading. The first
# page has the newest campaigns, the second the most active ones.
# Vyro is left out on purpose: its clipper rules ban automation and threaten a permanent ban.
BOARD_URLS = (
    "https://contentrewards.com/c/discover",
    "https://contentrewards.com/c/discover/clipping",
)
SITE = "https://contentrewards.com"
REFRESH_SEC = 1800
OFFLINE_RETRY_SEC = 60

_CARD = re.compile(
    r'<a\b([^>]*?)href="(/c/campaigns/([0-9a-f-]{36}))[^"]*"([^>]*)>(.*?)</a>', re.S | re.I
)
_LABEL = re.compile(r'(?:aria-label|alt)="([^"]+)"')
_STATUS = re.compile(r'\$([\d,.]+) of \$([\d,.]+) budget left\. Status: ([^.<>"\\]+)')
# A hint from the name alone, because the details are only visible after joining. Advertising
# gambling can be illegal, for example in Germany.
_GAMBLING = re.compile(
    r"\b(casino|bets?|betting|slots?|poker|gambling|lottery|lotto|rips|stake|roobet|rainbet|gamdom)\b", re.I
)
_DIRECTION_MARKS = dict.fromkeys(range(0x2066, 0x206A))


@dataclass(frozen=True)
class Offer:
    """One paid campaign on the public board."""

    id: str
    url: str
    name: str
    brand: str
    age: str
    kind: str  # "views", "post" or "pool"
    rate_usd: Optional[float]  # the top rate, per 1,000 views or per post
    budget_usd: Optional[float]
    left_usd: Optional[float]  # unknown for prize pools
    clippers: int
    platforms: list[str]
    by_country: bool

    @property
    def left_pct(self) -> Optional[float]:
        if self.left_usd is None or not self.budget_usd:
            return None
        return round(100 * self.left_usd / self.budget_usd, 1)

    @property
    def gambling(self) -> bool:
        return bool(_GAMBLING.search(f"{self.name} {self.brand}"))

    def to_dict(self) -> dict[str, Any]:
        room = None if self.left_usd is None else round(self.left_usd / (self.clippers + 1), 2)
        extra = {"left_pct": self.left_pct, "left_per_clipper": room, "gambling": self.gambling}
        return {**asdict(self), **extra}


def _amount(text: str) -> Optional[float]:
    """Read "$1.6K", "$22K" or "410"."""
    match = re.fullmatch(r"\$?([\d,]+(?:\.\d+)?)([KM]?)", text)
    if match is None:
        return None
    return float(match[1].replace(",", "")) * {"": 1, "K": 1_000, "M": 1_000_000}[match[2]]


def parse_board(page: str) -> list[Offer]:
    """Read every campaign card on a Discover page. Cards it cannot read are left out."""
    page = re.sub(r"<(script|style)\b.*?</\1>", "", page, flags=re.S | re.I)
    offers: dict[str, Offer] = {}
    for before, path, card_id, after, inner in _CARD.findall(page):
        labels = [html.unescape(label) for label in _LABEL.findall(before + after + inner)]
        name = next((label[8:].strip() for label in labels if label.startswith("Preview ")), "")
        parts = [
            html.unescape(p).translate(_DIRECTION_MARKS).strip()
            for p in re.split(r"<[^>]+>", inner)
        ]
        parts = [p for p in parts if p]
        if not name or name not in parts or card_id in offers:
            continue
        at = parts.index(name)
        facts = parts[at + 1 :]
        pool = next((p for p in facts if p.endswith(" pool")), None)
        budget = left = rate = None
        kind, clippers, pay = "views", None, facts
        if pool is not None:
            kind, budget = "pool", _amount(pool[:-5])
            clippers = _amount(facts[0])
        elif "/" in facts[1:-1]:
            slash = facts.index("/")
            spent, budget = _amount(facts[slash - 1]), _amount(facts[slash + 1])
            if spent is not None and budget is not None:
                left = max(0.0, budget - spent)
            clippers = _amount(facts[slash + 2]) if len(facts) > slash + 2 else None
            pay = facts[slash + 3 :]
        if kind == "views":
            kind = "post" if "/post" in "".join(pay) else "views"
            rate = max(
                (float(r) for p in pay for r in re.findall(r"\$(\d+(?:\.\d+)?)", p)), default=None
            )
            if rate is None:
                continue
        offers[card_id] = Offer(
            id=card_id,
            url=SITE + path,
            name=name,
            brand=parts[0] if at else "",
            age=parts[at - 1] if at >= 2 else "",
            kind=kind,
            rate_usd=rate,
            budget_usd=budget,
            left_usd=left,
            clippers=int(clippers or 0),
            platforms=[p for p in ("TikTok", "Instagram", "YouTube", "X") if p in labels],
            by_country=any("by viewer country" in p for p in facts),
        )
    return list(offers.values())


def fetch_page(url: str) -> str:
    """Download a public web page or feed. Raises OSError when offline."""
    headers = {"User-Agent": f"clipping-engine/{__version__}", "Accept-Encoding": "gzip"}
    with urllib.request.urlopen(
        urllib.request.Request(url, headers=headers), timeout=20
    ) as response:
        raw = response.read()
        if response.headers.get("Content-Encoding") == "gzip":
            raw = gzip.decompress(raw)
    return raw.decode("utf-8", errors="replace")


def parse_status(page: str) -> Optional[dict[str, Any]]:
    """Read the budget and status line of one campaign's own page."""
    match = _STATUS.search(html.unescape(page))
    if match is None:
        return None
    left, budget = (float(match[n].replace(",", "")) for n in (1, 2))
    return {
        "left_pct": round(100 * left / budget, 1) if budget else None,
        "open": match[3].strip() == "Accepting clips",
    }


def _describe(offer: Offer) -> str:
    if offer.kind == "pool":
        money = f"${offer.budget_usd or 0:,.0f} prize pool shared by views"
    else:
        unit = "per post" if offer.kind == "post" else "per 1,000 views"
        money = f"${offer.rate_usd:g} {unit}"
        if offer.left_usd is not None:
            money += f", ${offer.left_usd:,.0f} left"
    where = f" on {', '.join(offer.platforms)}" if offer.platforms else ""
    note = " Pays by viewer country, so check yours." if offer.by_country else ""
    return f"{money}{where}. {offer.clippers} clippers so far.{note}"


class Board:
    """The campaign list. It refreshes itself while online and keeps the last list when offline."""

    def __init__(self, root: Path, notifier: Notifier) -> None:
        self.path = root / "work" / "board.json"
        self.campaigns_csv = root / "data" / "campaigns.csv"
        self.notifier = notifier
        self.lock = threading.Lock()
        self.problem = ""
        self.state: dict[str, Any] = {"updated": 0.0, "offers": [], "seen": [], "followed": {}}
        if self.path.is_file():
            try:
                self.state.update(json.loads(self.path.read_text(encoding="utf-8")))
            except ValueError:
                pass  # only a cache, and the next refresh rebuilds it
        self.next_try = self.state["updated"] + REFRESH_SEC

    def campaigns(self) -> list[Campaign]:
        """Return the user's own active campaigns with live budgets where the board knows them."""
        return load_campaigns(self.campaigns_csv, live=self.state["followed"])

    def refresh(self) -> None:
        """Fetch the board and announce what changed. Raises OSError when offline."""
        with self.lock:
            offers = {o.id: o for url in BOARD_URLS for o in parse_board(fetch_page(url))}
            if not offers:
                raise ValueError("Content Rewards changed its page, so the list could not be read.")
            before = self.state
            followed = {}
            for campaign in load_campaigns(self.campaigns_csv):
                if campaign.url.startswith(SITE + "/c/campaigns/"):
                    status = parse_status(fetch_page(campaign.url))
                    if status is not None:
                        followed[campaign.url] = {**status, "name": campaign.name}
            self.state = {
                "updated": time.time(),
                "offers": [o.to_dict() for o in offers.values()],
                "seen": list(dict.fromkeys([*before["seen"], *offers]))[-5000:],
                "followed": followed,
            }
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self.path.write_text(json.dumps(self.state, ensure_ascii=False), encoding="utf-8")
        if before["seen"]:  # on the very first load everything is new, so stay quiet
            known = set(before["seen"])
            self._announce_new([o for o in offers.values() if o.id not in known])
        self._announce_changes(before["followed"], followed)

    def _announce_new(self, offers: list[Offer]) -> None:
        floor = self.notifier.data["min_rate"]
        good = [
            o
            for o in offers
            if (o.rate_usd is None or o.rate_usd >= floor)
            and (o.left_pct is None or o.left_pct >= MIN_POOL_PCT)
            and not o.gambling
        ]
        if len(good) > 3:
            names = ", ".join(o.name for o in good[:3])
            self.notifier.add(
                "campaign", f"{len(good)} new campaigns", f"{names} and more.", BOARD_URLS[0]
            )
            return
        for offer in good:
            self.notifier.add("campaign", f"New: {offer.name}", _describe(offer), offer.url)

    def _announce_changes(self, before: dict[str, Any], now: dict[str, Any]) -> None:
        for url, status in now.items():
            old = before.get(url)
            if old is None:
                continue
            name, left, was = status["name"], status["left_pct"], old["left_pct"]
            if old["open"] and not status["open"]:
                self.notifier.add("budget", f"Stopped: {name}", "It no longer accepts clips.", url)
            elif status["open"] and not old["open"]:
                self.notifier.add("campaign", f"Open again: {name}", "It accepts clips again.", url)
            elif None not in (left, was) and left < MIN_POOL_PCT <= was:
                self.notifier.add(
                    "budget", f"Running low: {name}", f"Only {left:g}% of the budget is left.", url
                )

    def tick(self) -> None:
        """Send due reminders, and refresh when the list is old or the internet may be back."""
        now = time.time()
        self.notifier.send_due(now)
        if now < self.next_try:
            return
        try:
            self.refresh()
            self.problem = ""
            self.next_try = now + REFRESH_SEC
        except (urllib.error.HTTPError, ValueError) as exc:  # reached the site, so do not hammer it
            self.problem = str(exc)
            self.next_try = now + REFRESH_SEC
        except OSError:
            self.problem = "offline"
            self.next_try = now + OFFLINE_RETRY_SEC

    def keep_fresh(self) -> None:
        """Run forever in a background thread."""
        while True:
            try:
                self.tick()
            except Exception as exc:  # the Studio must keep running without the board
                self.problem = str(exc)
                self.next_try = time.time() + REFRESH_SEC
            time.sleep(15)

    def use(self, offer_id: str) -> str:
        """Add a campaign from the board to data/campaigns.csv and return its name there."""
        offer = next((o for o in self.state["offers"] if o["id"] == offer_id), None)
        if offer is None:
            raise ValueError("That campaign is no longer on the board.")
        name = f"Content Rewards / {offer['name']}"
        # By name too, because an older campaigns.csv may have no column for the link.
        mine = next((c for c in self.campaigns() if offer["url"] == c.url or c.name == name), None)
        if mine is None:
            save_row(
                self.campaigns_csv,
                {
                    "platform": "Content Rewards",
                    "creator_or_brand": offer["name"],
                    "cpm_usd": f"{offer['rate_usd']:g}" if offer["rate_usd"] else "",
                    "pool_remaining_pct": f"{offer['left_pct']:g}" if offer["left_pct"] else "",
                    "source_url_or_path": offer["url"],
                    "campaign_url": offer["url"],
                    "brief_rules": "Join the campaign to see its rules, then add them in data/campaigns.csv",
                    "required_hashtags": "#ad",
                    "status": "active",
                },
            )
            # The sheet may have changed an unsafe name, so return it the way it reads there.
            mine = next((c for c in self.campaigns() if offer["url"] == c.url), None)
        return mine.name if mine else name
