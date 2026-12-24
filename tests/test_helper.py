"""The Studio's helper: what it understands, what it suggests and what it refuses to guess."""

from __future__ import annotations

import pytest

from clipping_engine import helper
from clipping_engine.helper import reply, todo


@pytest.fixture(autouse=True)
def no_local_ai(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(helper, "has_ollama_model", lambda: False)


def offer(name: str, rate: float = 2.0, room: float = 100.0, **changes) -> dict:
    values = {
        "id": name,
        "name": name,
        "url": f"https://contentrewards.com/c/campaigns/{name}",
        "kind": "views",
        "rate_usd": rate,
        "left_pct": 80.0,
        "left_per_clipper": room,
        "platforms": ["TikTok", "Instagram"],
    }
    return {**values, **changes}


def facts(**changes) -> dict:
    values = {
        "inbox": [],
        "waiting": [],
        "working": [],
        "reviews": [],
        "channels": [],
        "unposted": 0,
        "unrated": 0,
        "results": {"clips": 0, "views": 0, "earned": 0.0, "per_clip": 0.0},
        "offers": [],
        "mine": [],
        "campaign": "",
        "min_rate": 1.0,
    }
    return {**values, **changes}


def video(name: str) -> dict:
    return {"name": name, "path": f"/inbox/{name}"}


@pytest.mark.parametrize(
    ("text", "topic"),
    [
        # Real messages, typos included.
        ("whrere do we post stuff", "post"),
        ("is this compatzible wiith the mr beast idea for clippihng", "vyro"),
        ("if the campaign is stoppped is ther any other way to ewarn money any aalternative campayign", "campaigns"),
        ("do i also have the document or feature for how to use thiis tool to earn money", "money"),
        ("i really need to make mony wiht this", "money"),
        ("please make clips from my newest vidoe", "make"),
        ("make 3 clips from talk.mp4", "make"),
        ("https://www.youtube.com/watch?v=abc", "make"),
        ("how much money did I make?", "results"),
        ("which campaign pays the most", "campaigns"),
        ("How do I get paid?", "money"),
        ("how to make money with clips", "money"),
        ("what should i do now", "next"),
        ("can i use it on my iphone", "phone"),
        ("do i need #ad", "rules"),
        ("is my video too long", "clips"),  # a question about clips must not start a job
        ("is https://x.example/v allowed", "rules"),
        ("how do i find clients", "clients"),
        ("make clips for my client", "make"),
        ("there is a problem with the banner", None),
    ],
)
def test_plain_requests_are_understood(text: str, topic) -> None:
    assert helper._topic(text) == topic


def test_only_a_clear_request_starts_a_job() -> None:
    state = facts(inbox=[video("talk.mp4")], waiting=[video("talk.mp4")])
    for text in ("is my video too long", "how to make money with clips", "blah", "best campaign"):
        assert "make" not in reply(text, state)


def test_make_clips_finds_the_right_video_and_number() -> None:
    old, new = video("old.mp4"), video("episode 12.mp4")
    state = facts(inbox=[new, old], waiting=[new], campaign="Vyro / Acme")

    def job(text: str) -> tuple[str, int]:
        wish = reply(text, state)["make"]
        return wish["source"], wish["count"]

    assert job("make clips") == (new["path"], 3)
    assert job("Make 5 short clips from OLD.mp4") == (old["path"], 5)
    assert job("make clips from episode 12.mp4") == (new["path"], 3)
    assert job("make 2 clips from https://youtu.be/abc?t=5.") == ("https://youtu.be/abc?t=5", 2)
    assert "Vyro / Acme" in reply("make clips", state)["say"]
    assert "no ad label" in reply("make clips", {**state, "campaign": ""})["say"]

    empty = reply("make clips", facts())
    assert "empty" in empty["say"] and "make" not in empty


def test_campaign_tips_fit_the_question() -> None:
    offers = [
        offer("small-room", room=5),
        offer("big-room", room=900),
        offer("youtube-only", room=800, platforms=["YouTube"]),
        offer("well-paid", rate=3.0, room=50),
        offer("cheap", rate=0.5, room=9999),
        offer("nearly-empty", left_pct=5.0, room=9999),
        offer("casino", room=9999, gambling=True),
        offer("mine", room=9999),
        offer("pool", kind="pool", rate=None, room=None),
    ]
    state = facts(offers=offers, mine=[{"name": "Mine", "url": offers[7]["url"]}])

    def names(text: str) -> list[str]:
        return [o["name"] for o in reply(text, state).get("offers", [])]

    assert names("best campaigns") == ["big-room", "youtube-only", "well-paid"]
    assert names("best campaign for reels") == ["big-room", "well-paid", "small-room"]
    assert names("campaigns that pay $2,50") == ["well-paid"]
    nothing = reply("campaigns that pay 9 dollars on tiktok", state)
    assert "offers" not in nothing and "$9" in nothing["say"] and "TikTok" in nothing["say"]
    assert "not loaded" in reply("best campaigns", facts())["say"]


def test_todo_puts_what_earns_first_and_always_has_a_next_step() -> None:
    assert [step["buttons"][0]["ask"] for step in todo(facts())] == ["Best campaigns"]
    acme = {"name": "Vyro / Acme", "url": "https://x.example"}
    busy = facts(
        unposted=1, waiting=[video("a.mp4"), video("b.mp4"), video("c.mp4")], unrated=2, mine=[acme]
    )
    assert [step["say"] for step in todo(busy)] == [
        "1 clip is ready to post.",
        "a.mp4 has no clips yet.",
        "b.mp4 has no clips yet.",
        "Add the views and payout for 2 posts.",
    ]
    # Every button that asks something has to be understood again.
    assert reply(todo(busy)[1]["buttons"][0]["ask"], busy)["make"]["source"] == "/inbox/a.mp4"
    (idle,) = todo(facts(mine=[acme]))
    assert "Vyro / Acme" in idle["say"] and idle["buttons"][0]["url"] == "https://x.example"
    assert reply("what now", busy)["steps"] == todo(busy)


def test_client_work_comes_first_and_shows_its_progress() -> None:
    kit = {"slug": "ep-12", "title": "Episode 12", "client": "Nord", "clips": 1, "note": "Left out 1 moment."}
    state = facts(reviews=[kit], working=["Working on Episode 13 for Nord: Rendering"], channels=["Nord"])
    progress, review = todo(state)
    assert progress == {"say": "Working on Episode 13 for Nord: Rendering", "buttons": []}
    assert review["say"].startswith("1 clip for Nord from Episode 12.")
    assert review["say"].endswith("Left out 1 moment.")
    assert [b.get("kit") or b.get("review") for b in review["buttons"]] == ["ep-12", "ep-12"]
    (quiet,) = todo(facts(channels=["Nord", "Süd"]))  # nobody who only has clients needs campaign tips
    assert "Nord and Süd" in quiet["say"] and quiet["buttons"] == []


def test_results_are_real_numbers() -> None:
    assert "No results yet" in reply("how much did i earn", facts())["say"]
    results = {"clips": 4, "views": 52_000, "earned": 1234.5, "per_clip": 308.63}
    say = reply("show my results", facts(results=results))["say"]
    assert "$1,234.50" in say and "4 clips" in say and "52,000 views" in say


def test_the_local_ai_only_picks_a_topic(monkeypatch: pytest.MonkeyPatch) -> None:
    asked, answers = [], ["clips", "none", "make", "delete everything", TimeoutError("slow")]

    def model(prompt: str, schema: dict, timeout: float) -> dict:
        asked.append(prompt)
        answer = answers.pop(0)
        if isinstance(answer, Exception):
            raise answer
        return {"topic": answer}

    monkeypatch.setattr(helper, "has_ollama_model", lambda: True)
    monkeypatch.setattr(helper, "ask_ollama", model)
    state = facts(inbox=[video("talk.mp4")], waiting=[video("talk.mp4")])

    said = reply("kannst du das Material schneiden", state)
    assert "make" not in said  # a guess offers a button, it never starts work
    assert said["buttons"][0]["ask"] == "Make clips from talk.mp4"
    while answers:
        assert "did not understand" in reply("kannst du das Material schneiden", state)["say"]
    reply("best campaigns", state)
    assert len(asked) == 5  # a rule matched this time, so the model was not needed


def test_every_button_in_every_answer_leads_somewhere() -> None:
    buttons = [b for _say, some in helper._ANSWERS.values() for b in some] + reply("blah", facts())["buttons"]
    for button in buttons:
        assert button.get("go") in {"#results", "#settings", "#save"} or helper._topic(button["ask"])
