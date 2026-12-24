"""The Studio's helper: says what to do next, answers common questions and starts work when asked.

Every answer comes from the user's own data or from the texts below. An optional local AI may pick
the topic of a question that no rule understands, but it never writes the answer or starts a job.
"""

from __future__ import annotations

import difflib
import re
from typing import Any, Optional

from clipping_engine.hooks import ask_ollama, has_ollama_model

DEFAULT_CLIPS = 3

# With a real host: "http:///folder" has none, and other code would take it for a file.
_LINK = r"https?://[^\s<>\"\\/?#][^\s<>\"]*"
# The first matching rule wins, so commands and narrow questions come before broad words.
_RULES = (
    ("results", r"\bhow much\b.*\b(earn|earned|make|made|get|got)\b|\bresults?\b|\bwhich hooks?\b"),
    ("make", r"^(please |can you |could you |now )*(make|cut|create|render|clip)\b(?!.*\b(money|cash|living)\b)"),
    ("vyro", r"\b(beast|mrbeast|vyro)\b"),
    (
        "campaigns",
        r"\b(other|alternative|another|new|best|which|find|better|top|show|highest)\b"
        r".*\b(campaigns?|creators?|offers?|brands?|pays?)\b",
    ),
    ("post", r"\b(where|how|when|which)\b.*\b(post|upload|submit|publish)\b"),
    ("money", r"\b(paid|earn|money|income|payouts?|cash)\b"),
    ("campaigns", r"\b(campaigns?|creators?|offers?|brands?|pays?)\b"),
    ("rules", r"#ad\b|\b(anzeige|werbung|label|allowed|legal|copyright|rights|banned|rules?)\b"),
    ("phone", r"\b(phone|iphone|android|mobile)\b"),
    ("clips", r"\b(clips?|shorts?|videos?|inbox)\b"),
    ("next", r"\b(next|now|begin|stuck|help|start)\b"),
)
# Words a typo may be repaired to. The second line only stops common words from being "repaired".
_KNOWN = (
    "campaign campaigns creator creators alternative another offer offers brand pays which where when "
    "there their these other that what with beast mrbeast vyro "
    "money earn earned paid payout income post upload submit publish clip clips make create render cut "
    "video videos inbox newest results result hook hooks label allowed legal copyright rights rules "
    "phone iphone android next help start stuck best better highest"
).split()

_APPS = {
    "TikTok": r"\btik ?tok\b",
    "Instagram": r"\binsta(gram)?\b|\breels?\b",
    "YouTube": r"\byoutube\b|\bshorts\b",
    "X": r"\btwitter\b|\bon x\b",
}

_BEST = {"label": "Best campaigns", "ask": "Best campaigns"}
_MONEY = {"label": "How do I earn money?", "ask": "How do I earn money?"}
_POST = {"label": "Where do I post?", "ask": "Where do I post?"}
_RESULTS = {"label": "Open Results", "go": "#results"}

_ANSWERS: dict[str, tuple[str, list[dict[str, str]]]] = {
    "post": (
        "Post each clip yourself on your own TikTok, Instagram or YouTube account. In the Post step, choose the "
        "app and the Studio checks your text against the campaign's rules. Then press I posted it. Content "
        "Rewards gives you 30 minutes to paste the post's link on the campaign page.",
        [{"label": "Show my clips", "go": "#save"}],
    ),
    "money": (
        "1. Pick a campaign and join it on its own page.\n"
        "2. Make clips from the video that campaign gives you.\n"
        "3. Post them on your own accounts, with the ad label first.\n"
        "4. Paste each post's link on the campaign page within 30 minutes.\n"
        "5. The campaign checks the clip and then pays per 1,000 views.\n"
        "Most clips earn very little, so check Results and repeat what works. Making clips for one client at a "
        "fixed monthly price is steadier. Save their logo and colors under Clients in Settings.",
        [_BEST, {"label": "Set up a client", "go": "#settings"}],
    ),
    "rules": (
        "Use only the video a campaign or client gives you. Start the post text with the ad label: #ad in English, "
        "Anzeige in German. A clip reused for a second campaign gets rejected, and bought views get accounts "
        "banned.",
        [],
    ),
    "vyro": (
        "Yes. MrBeast runs his campaigns on Vyro. Join there yourself, download the video it gives you, put the file "
        "in the inbox folder and tell me to make clips. Vyro's rules ban bots and automation, so I never read or "
        "post anything there. Submit your clips on its site by hand.",
        [_BEST],
    ),
    "phone": (
        "On your computer, press Use on your phone at the top. It gives you a private link that works on the same "
        "Wi-Fi. Alerts can reach your phone too. Turn that on in Settings.",
        [{"label": "Open Settings", "go": "#settings"}],
    ),
}


def _plain(text: str) -> str:
    """Lowercase the text and repair typos in the words the rules look for."""

    def repair(word: re.Match[str]) -> str:
        return next(iter(difflib.get_close_matches(word[0], _KNOWN, n=1, cutoff=0.8)), word[0])

    return re.sub(r"[a-z]{4,}", repair, text.lower())


def _topic(text: str) -> Optional[str]:
    if re.fullmatch(_LINK, text.strip()):
        return "make"
    plain = _plain(text)
    return next((topic for topic, rule in _RULES if re.search(rule, plain)), None)


def _guess_topic(text: str) -> Optional[str]:
    """Let the local AI pick the topic, if Ollama is running."""
    if not has_ollama_model():
        return None
    meaning = {
        "campaigns": "which paid campaigns or creators to clip for",
        "clips": "making clips from a video",
        "results": "how much was earned, or what works",
        "post": "where or how to post or submit a clip",
        "money": "how to earn money or get paid",
        "rules": "what is allowed, ad labels, copyright",
        "vyro": "MrBeast or the Vyro site",
        "phone": "using the app on a phone",
        "next": "what to do now",
        "none": "anything else",
    }
    listing = "\n".join(f"{name}: {about}" for name, about in meaning.items())
    schema = {
        "type": "object",
        "properties": {"topic": {"type": "string", "enum": list(meaning)}},
        "required": ["topic"],
    }
    try:
        prompt = f"Pick the topic of the message.\n\n{listing}\n\nMessage: {text}"
        topic = ask_ollama(prompt, schema, timeout=30.0)["topic"]
    except Exception as exc:  # an optional extra must never break the helper
        print(f"The local AI did not answer: {exc!r}")
        return None
    return topic if topic in meaning and topic != "none" else None


def _amount(count: int, thing: str) -> str:
    return f"1 {thing}" if count == 1 else f"{count} {thing}s"


def todo(facts: dict[str, Any]) -> list[dict[str, str]]:
    """List what to do next, each with the button that does it. What earns soonest comes first."""
    steps = []
    if facts["unposted"]:
        verb = "is" if facts["unposted"] == 1 else "are"
        ready = f"{_amount(facts['unposted'], 'clip')} {verb} ready to post."
        steps.append({"say": ready, "label": "Show", "go": "#save"})
    for video in facts["waiting"][:2]:
        ask = f"Make clips from {video['name']}"
        steps.append({"say": f"{video['name']} has no clips yet.", "label": "Make clips", "ask": ask})
    if facts["unrated"]:
        missing = f"Add the views and payout for {_amount(facts['unrated'], 'post')}."
        steps.append({"say": missing, **_RESULTS})
    if not facts["mine"]:
        steps.append({"say": "Pick a campaign that pays.", **_BEST})
    elif not steps:
        now = next((c for c in facts["mine"] if c["name"] == facts["campaign"]), facts["mine"][0])
        say = f"Get the next video for {now['name']}. Paste its link here or put the file in the inbox folder."
        steps.append({"say": say, **({"label": "Open campaign", "url": now["url"]} if now["url"] else _BEST)})
    return steps


def _make(text: str, facts: dict[str, Any]) -> dict[str, Any]:
    link = re.search(_LINK, text)
    wanted = re.search(r"\b(1[0-5]|[1-9]) (?:\w+ )?(?:clips?|shorts?)\b", text.lower())
    named = [v for v in facts["inbox"] if v["name"].lower() in text.lower()]
    videos = sorted(named, key=lambda v: -len(v["name"])) or facts["waiting"] or facts["inbox"]
    if link is None and not videos:
        say = "The inbox folder is empty. Paste a link to the campaign's video here, or put the file in that folder."
        return {"say": say, "buttons": [_BEST]}
    source, name = (link[0].rstrip(".,;)"), "that link") if link else (videos[0]["path"], videos[0]["name"])
    count = int(wanted[1]) if wanted else DEFAULT_CLIPS
    rules = f"for {facts['campaign']}" if facts["campaign"] else "without a campaign, so no ad label is added"
    return {
        "say": f"I am making up to {_amount(count, 'clip')} from {name}, {rules}. You can lock your phone. An "
        "alert tells you when they are ready.",
        "make": {"source": source, "count": count},
    }


def _campaigns(text: str, facts: dict[str, Any]) -> dict[str, Any]:
    if not facts["offers"]:
        return {"say": "The campaign list is not loaded yet. It loads by itself once you are online."}
    app = next((name for name, words in _APPS.items() if re.search(words, text)), "")
    rate = re.search(r"\$ ?(\d+(?:[.,]\d+)?)|(\d+(?:[.,]\d+)?) ?(?:\$|dollars?\b|usd\b)", text)
    floor = float((rate[1] or rate[2]).replace(",", ".")) if rate else facts["min_rate"]
    mine = {campaign["url"] for campaign in facts["mine"]}
    good = [
        offer
        for offer in facts["offers"]
        if offer["kind"] == "views"
        and offer["rate_usd"] >= floor
        and (not app or app in offer["platforms"])
        and (offer["left_pct"] is None or offer["left_pct"] >= 10)
        and offer["url"] not in mine
        and not offer.get("gambling")
    ]
    good.sort(key=lambda offer: -(offer["left_per_clipper"] or 0))
    pay = f"at least ${floor:g} per 1,000 views{' on ' + app if app else ''}"
    if not good:
        return {"say": f"No open campaign pays {pay} right now. Try a lower amount or another app."}
    return {
        "say": f"These pay {pay} and have the most money left per clipper. Open one to read its rules and join, "
        "then press Use it.",
        "offers": good[:3],
    }


def _results(facts: dict[str, Any]) -> dict[str, Any]:
    r = facts["results"]
    if not r["clips"]:
        say = "No results yet. After posting, press I posted it. Add the views and payout a few days later."
    else:
        say = (
            f"You earned ${r['earned']:,.2f} from {_amount(r['clips'], 'clip')} with {r['views']:,} views. "
            f"That is ${r['per_clip']:,.2f} per clip."
        )
    return {"say": say, "buttons": [_RESULTS]}


def reply(text: str, facts: dict[str, Any]) -> dict[str, Any]:
    """Answer one message. The result may also hold ``buttons``, ``offers``, and ``make``: a job to start."""
    topic = _topic(text) or _guess_topic(text)
    if topic == "make":
        return _make(text, facts)
    if topic == "campaigns":
        return _campaigns(_plain(text), facts)
    if topic == "results":
        return _results(facts)
    if topic == "next":
        return {"say": "Do this next:", "steps": todo(facts)}
    if topic == "clips":
        say = "Paste a link to the campaign's video here, or put the file in the inbox folder and say: make clips."
        videos = (facts["waiting"] or facts["inbox"])[:2]
        buttons = [{"label": f"Make clips from {v['name']}", "ask": f"Make clips from {v['name']}"} for v in videos]
        return {"say": say, "buttons": buttons}
    if topic in _ANSWERS:
        say, buttons = _ANSWERS[topic]
        return {"say": say, "buttons": buttons}
    return {
        "say": "I did not understand that. I can find campaigns, make clips, add up your results, and explain "
        "posting, payment and the rules.",
        "buttons": [_BEST, _MONEY, _POST],
    }
