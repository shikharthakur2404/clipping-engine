"""The live campaign board, its alerts, and what happens offline. No test touches the internet."""

from __future__ import annotations

import gzip
import json
import threading
import time
import urllib.error
import urllib.request
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

import pytest

from clipping_engine import board as board_module
from clipping_engine import cli, notify
from clipping_engine.board import REFRESH_SEC, Board, parse_board, parse_status
from clipping_engine.compliance import load_campaigns
from clipping_engine.notify import Notifier
from clipping_engine.sheets import save_row


def _id(n: int) -> str:
    return f"00000000-0000-4000-8000-{n:012d}"


def _card(n: int, name: str, *facts: str, platforms=("TikTok", "Instagram")) -> str:
    """One campaign card, shaped like the real page: labels in attributes, facts in nested spans."""
    icons = "".join(f'<img alt="{p}" src="x.png">' for p in platforms)
    texts = "".join(f"<span><b>{fact}</b></span>" for fact in facts)
    return (
        f'<div><a class="c" aria-label="Preview {name}" href="/c/campaigns/{_id(n)}?group=1">'
        f"<span></span><p>Clip Co</p><p>·</p><p>5d</p><h3>{name}</h3>{icons}{texts}</a></div>"
    )


def _views(n: int, name: str, spent="$1.6K", budget="$5K", clippers="71", rate="$2") -> str:
    return _card(n, name, spent, "/", budget, clippers, rate, "/1K")


PAGE = (
    '<script>var x = "<a href=\\"/c/campaigns/none\\">";</script>'
    + _views(1, "META-KLAGE | $5,000 Budget &amp; more")
    + _card(
        2,
        "SEGA Demo",
        "$1.7K",
        "/",
        "$22K",
        "68",
        "Up to $2.00 per 1K views, by viewer country",
        "Up to",
        "$2.00",
        "/1K",
    )
    + _card(3, "Big Pool", "1.5K", "\u2066$30K\u2069 pool", platforms=("X",))
    + _card(4, "Range Pay", "$47.9K", "/", "$145.1K", "1.1K", "$1–$2", "/1K")
    + _card(5, "Per Post", "$0", "/", "$2K", "0", "$2", "/post")
    + '<a href="/c/campaigns/not-an-id">Broken</a>'
)


def test_every_kind_of_campaign_card_is_read() -> None:
    meta, sega, pool, spread, post = parse_board(PAGE)
    assert meta.name == "META-KLAGE | $5,000 Budget & more"
    assert (meta.rate_usd, meta.budget_usd, meta.left_usd, meta.clippers) == (
        2.0,
        5000.0,
        3400.0,
        71,
    )
    assert (meta.kind, meta.brand, meta.age, meta.left_pct) == ("views", "Clip Co", "5d", 68.0)
    assert meta.platforms == ["TikTok", "Instagram"] and not meta.by_country
    assert meta.url == f"https://contentrewards.com/c/campaigns/{_id(1)}"
    assert sega.by_country and sega.rate_usd == 2.0
    assert (pool.kind, pool.budget_usd, pool.left_usd, pool.clippers) == (
        "pool",
        30_000.0,
        None,
        1500,
    )
    assert pool.platforms == ["X"] and pool.rate_usd is None
    assert (spread.rate_usd, spread.clippers) == (2.0, 1100)
    assert (post.kind, post.rate_usd) == ("post", 2.0)
    assert meta.to_dict()["left_per_clipper"] == pytest.approx(3400 / 72, abs=0.01)
    assert parse_board("<html>redesigned</html>") == []


def test_status_line_of_one_campaign() -> None:
    page = 'x "lead":"Co pays creators $2.00 per 1,000 views. $3,393.23 of $5,000.00 budget left. Status: {}."'
    assert parse_status(page.format("Accepting clips")) == {"left_pct": 67.9, "open": True}
    assert parse_status(page.format("Paused")) == {"left_pct": 67.9, "open": False}
    assert parse_status("nothing here") is None


class Site:
    """Replaces the website: serves pages, or fails like a missing connection."""

    def __init__(self, monkeypatch: pytest.MonkeyPatch, cards: str) -> None:
        self.cards, self.status, self.error, self.requests = cards, "", None, 0
        monkeypatch.setattr(board_module, "fetch_page", self._get)

    def _get(self, url: str) -> str:
        self.requests += 1
        if self.error is not None:
            raise self.error
        return self.status if "/c/campaigns/" in url else self.cards


@pytest.fixture
def root(tmp_path: Path) -> Path:
    (tmp_path / "data").mkdir()
    return tmp_path


def _titles(board: Board) -> list[str]:
    return [item["title"] for item in board.notifier.data["items"]]


def _make(root: Path) -> Board:
    return Board(root, Notifier(root / "work" / "notifications.json"))


def test_only_new_and_worthwhile_campaigns_raise_an_alert(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site(monkeypatch, PAGE)
    board = _make(root)
    board.refresh()
    assert len(board.state["offers"]) == 5 and _titles(board) == []  # the first load stays quiet

    site.cards += (
        _views(6, "Good One")
        + _views(7, "Low Pay", rate="$0.50")
        + _views(8, "Used Up", spent="$4.5K")
        + _views(9, "Lucky Casino Clips", rate="$9")
    )
    board.refresh()
    assert [o["name"] for o in board.state["offers"] if o["gambling"]] == ["Lucky Casino Clips"]
    assert _titles(board) == ["New: Good One"]
    assert (
        "$2 per 1,000 views, $3,400 left on TikTok, Instagram"
        in board.notifier.data["items"][0]["body"]
    )
    board.refresh()
    assert len(_titles(board)) == 1  # not announced twice

    site.cards = PAGE  # it leaves the list and comes back
    board.refresh()
    site.cards += _views(6, "Good One")
    board.refresh()
    assert len(_titles(board)) == 1

    site.cards += "".join(_views(n, f"Rush {n}") for n in range(20, 25))
    _make(root).refresh()  # a restarted Studio still knows what it has seen
    assert _titles(_make(root))[0] == "5 new campaigns"


def test_offline_keeps_the_list_and_recovers_by_itself(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site(monkeypatch, PAGE)
    _make(root).refresh()

    clock = [time.time()]
    monkeypatch.setattr(board_module.time, "time", lambda: clock[0])
    board = _make(root)  # restarted while the saved list is fresh
    site.requests = 0
    board.tick()
    assert site.requests == 0

    clock[0] += REFRESH_SEC + 1
    site.error = urllib.error.URLError("no connection")
    board.tick()
    assert board.problem == "offline" and len(board.state["offers"]) == 5
    site.error = None
    clock[0] += 61  # back online: noticed within about a minute
    board.tick()
    assert board.problem == "" and board.state["updated"] == clock[0]


def test_a_redesigned_page_does_not_wipe_the_list_or_hammer_the_site(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site(monkeypatch, PAGE)
    board = _make(root)
    board.refresh()
    clock = [time.time() + REFRESH_SEC + 1]
    monkeypatch.setattr(board_module.time, "time", lambda: clock[0])
    site.cards = "<html>new design</html>"
    board.tick()
    assert "changed its page" in board.problem and len(board.state["offers"]) == 5
    asked = site.requests
    clock[0] += 120
    board.tick()
    assert site.requests == asked


def test_using_a_campaign_then_following_its_budget(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    site = Site(monkeypatch, PAGE)
    line = "Co pays. ${} of $5,000.00 budget left. Status: {}."
    site.status = line.format("3,400.00", "Accepting clips")
    board = _make(root)
    board.refresh()
    name = board.use(_id(1))
    assert name == "Content Rewards / META-KLAGE | $5,000 Budget & more"
    assert board.use(_id(1)) == name  # adding it twice changes nothing
    campaign = board.campaigns()[0]
    assert len(board.campaigns()) == 1
    assert (campaign.cpm_usd, campaign.pool_remaining_pct, campaign.required_hashtags) == (
        "2",
        68.0,
        ["#ad"],
    )
    with pytest.raises(ValueError, match="no longer on the board"):
        board.use(_id(99))

    board.refresh()
    site.status = line.format("1,500.00", "Accepting clips")
    board.refresh()
    assert _titles(board) == [f"Running low: {name}"]
    assert board.campaigns()[0].pool_remaining_pct == 30.0
    assert "Only 30%" in board.campaigns()[0].warnings[0]
    site.status = line.format("1,400.00", "Paused")
    board.refresh()
    assert _titles(board)[0] == f"Stopped: {name}"
    assert any("stopped accepting" in w for w in board.campaigns()[0].warnings)
    site.status = line.format("4,000.00", "Accepting clips")
    board.refresh()
    assert _titles(board)[0] == f"Open again: {name}"


def test_new_rows_fit_the_file_they_are_added_to(tmp_path: Path) -> None:
    values = {"creator_or_brand": 'Müller; "Clips", live', "status": "active", "campaign_url": "u"}
    german = tmp_path / "german.csv"
    german.write_bytes("platform;creator_or_brand;status\r\nVyro;Mád;active".encode("cp1252"))
    save_row(german, values)
    assert german.read_bytes().startswith(
        "platform;creator_or_brand;status\r\nVyro;Mád;active\r\n".encode("cp1252")
    )
    assert [c.name for c in load_campaigns(german)] == ["Vyro / Mád", 'Müller; "Clips", live']

    excel = tmp_path / "excel.csv"
    excel.write_text("creator_or_brand,status\nA,active\n", encoding="utf-8-sig")
    save_row(excel, values)
    assert excel.read_bytes().count(b"\xef\xbb\xbf") == 1
    assert len(load_campaigns(excel)) == 2

    fresh = tmp_path / "data" / "campaigns.csv"
    save_row(fresh, values)
    assert load_campaigns(fresh)[0].name == 'Müller; "Clips", live'


def test_a_campaign_name_cannot_become_a_formula_in_german_excel(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    Site(monkeypatch, _views(1, "Acme;=1+1;  Clips"))
    board = _make(root)
    board.refresh()
    name = board.use(_id(1))
    raw = (root / "data" / "campaigns.csv").read_text(encoding="utf-8")
    assert ";=" not in raw and "=1+1" in raw
    assert name in [c.name for c in board.campaigns()]  # the Studio finds it under this name
    assert board.use(_id(1)) == name and raw.count("\n") == 2  # still one row


def test_categories_can_be_switched_off_and_reminders_survive_a_restart(tmp_path: Path) -> None:
    path = tmp_path / "work" / "notifications.json"
    notifier = Notifier(path)
    notifier.change({"muted": ["clip", "nonsense"], "min_rate": 1.5})
    notifier.add("clip", "3 clips are ready", "")
    notifier.add("budget", "Running low", "")
    notifier.remind(1000.0, "deadline", "10 minutes left", "Submit it")

    later = Notifier(path)
    later.send_due(999.0)
    assert [i["title"] for i in later.data["items"]] == ["Running low"]
    later.send_due(1000.0)
    later.send_due(1001.0)
    assert [i["title"] for i in later.data["items"]] == ["10 minutes left", "Running low"]
    view = later.view()
    assert (view["unread"], view["muted"], view["min_rate"]) == (2, ["clip"], 1.5)
    later.change({"read": True})
    assert later.view()["unread"] == 0
    path.write_text("{broken", encoding="utf-8")
    assert Notifier(path).view()["items"] == []


def test_phone_push_is_off_until_asked_and_failures_are_harmless(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    received = []

    class Handler(BaseHTTPRequestHandler):
        def log_message(self, *args) -> None:
            return

        def do_POST(self) -> None:  # noqa: N802
            received.append(json.loads(self.rfile.read(int(self.headers["Content-Length"]))))
            self.send_response(200)
            self.end_headers()

    server = HTTPServer(("127.0.0.1", 0), Handler)
    threading.Thread(target=server.serve_forever, daemon=True).start()
    monkeypatch.setattr(notify, "NTFY_URL", f"http://127.0.0.1:{server.server_port}")
    notifier = Notifier(tmp_path / "n.json")
    notifier.add("campaign", "Before", "")
    assert received == []

    notifier.change({"phone": True})
    topic = notifier.data["topic"]
    assert len(topic) == len("clips-") + 16
    notifier.add("campaign", "New: Größe 🔥", "Pays $2", "https://example.com/c")
    assert received == [
        {
            "topic": topic,
            "title": "New: Größe 🔥",
            "message": "Pays $2",
            "tags": ["moneybag"],
            "click": "https://example.com/c",
        }
    ]
    server.shutdown()
    server.server_close()
    notifier.add("campaign", "Offline now", "")
    assert "Could not push" in capsys.readouterr().out
    assert notifier.data["items"][0]["title"] == "Offline now"
    notifier.change({"phone": False})
    assert notifier.data["topic"] == ""


def test_downloads_are_compressed_and_identify_the_tool(monkeypatch: pytest.MonkeyPatch) -> None:
    seen = {}

    class Reply:
        headers = {"Content-Encoding": "gzip"}

        def __enter__(self):
            return self

        def __exit__(self, *args) -> None:
            return

        def read(self) -> bytes:
            return gzip.compress("Größe".encode())

    def fake_open(request, timeout):
        seen.update(request.headers)
        return Reply()

    monkeypatch.setattr(urllib.request, "urlopen", fake_open)
    assert board_module.fetch_page("https://contentrewards.com/c/discover") == "Größe"
    assert seen["User-agent"].startswith("clipping-engine/")


def test_campaigns_command_lists_the_best_room_first(
    root: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    site = Site(monkeypatch, PAGE)
    pushed = []
    monkeypatch.setattr(
        Notifier, "_push", lambda self, topic, item: pushed.append((topic, item["title"]))
    )
    monkeypatch.setenv("NTFY_TOPIC", "secret-topic")
    args = ["campaigns", "--workdir", str(root), "--min-rate", "2"]
    assert cli.main(args) == 0
    lines = capsys.readouterr().out.splitlines()
    assert "Per Post" in lines[1] and "SEGA" in lines[2] and "only for some countries" in lines[2]
    assert not any("Big Pool" in line for line in lines)

    site.cards += _views(6, "Good One")
    assert cli.main(args) == 0
    assert pushed == [("secret-topic", "New: Good One")]
    assert "secret-topic" not in (root / "work" / "notifications.json").read_text(encoding="utf-8")

    assert cli.main([*args, "--test-alert"]) == 0
    assert pushed[-1] == ("secret-topic", "Test alert")

    site.error = urllib.error.URLError("no connection")
    assert cli.main(args) == 0  # still lists the saved campaigns
    assert "Could not update" in capsys.readouterr().err


def test_a_failed_push_fails_the_cloud_job_so_it_retries(
    root: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    Site(monkeypatch, PAGE)

    def refuse(request, timeout):
        raise urllib.error.HTTPError(notify.NTFY_URL, 429, "Too Many Requests", {}, None)

    monkeypatch.setattr(urllib.request, "urlopen", refuse)
    args = ["campaigns", "--workdir", str(root), "--test-alert"]
    assert cli.main(args) == 0  # on the computer the alert is still in the Studio's list
    monkeypatch.setenv("NTFY_TOPIC", "secret-topic")
    assert cli.main(args) == 1
