"""Web Studio: campaigns, trims, previews, phone playback and who is allowed in."""

from __future__ import annotations

import base64
import hashlib
import http.client
import io
import json
import os
import re
import shutil
import subprocess
import threading
import time
from pathlib import Path

import pytest

from clipping_engine import studio
from clipping_engine.models import ClipCandidate
from clipping_engine.overlays import has_pillow

needs_ffmpeg = pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
needs_pillow = pytest.mark.skipif(not has_pillow(), reason="Pillow not installed")

CAMPAIGNS = (
    "platform,creator_or_brand,cpm_usd,pool_remaining_pct,brief_rules,min_sec,max_sec,"
    "required_hashtags,credit_note,status\n"
    "Vyro,Acme,2,30,No watermarks,6,9,#ad #acme,Credit @acme,active\n"
    "Whop,Old,2,90,,,,,,closed\n"
)


class Client:
    """Talks to one running Studio port, like a browser on this computer would."""

    def __init__(self, port: int) -> None:
        self.port = port

    def call(self, path: str, body=None, **headers: str) -> tuple[int, dict[str, str], bytes]:
        conn = http.client.HTTPConnection("127.0.0.1", self.port, timeout=30)
        raw = body if isinstance(body, bytes) or body is None else json.dumps(body).encode()
        conn.request("GET" if body is None else "POST", path, raw, headers)
        res = conn.getresponse()
        result = res.status, dict(res.getheaders()), res.read()
        conn.close()
        return result

    def json(self, path: str, body=None, **headers: str) -> tuple[int, dict]:
        status, _headers, raw = self.call(path, body, **headers)
        return status, json.loads(raw)

    def finish(self, job_id: str) -> dict:
        for _ in range(300):
            job = self.json(f"/api/job/{job_id}")[1]
            if job["status"] != "running":
                return job
            time.sleep(0.1)
        raise AssertionError("job did not finish")


def _talk(folder: Path) -> Path:
    """Put a 14 s video with subtitles into a folder."""
    source = folder / "talk.mp4"
    subprocess.run(
        [
            *["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "testsrc2=s=320x180:d=14:r=15"],
            *["-f", "lavfi", "-i", "sine=frequency=300:duration=14", "-c:v", "libx264"],
            *["-preset", "ultrafast", "-c:a", "aac", "-shortest", str(source)],
        ],
        check=True,
    )
    source.with_suffix(".vtt").write_text(
        'WEBVTT\n\n00:00:01.000 --> 00:00:08.000\nStop making this "secret" mistake with money.\n\n'
        "00:00:08.000 --> 00:00:13.500\nHere is the truth.\n",
        encoding="utf-8",
    )
    return source


def _rendered(state, title: str = "My clip", campaign: str = "Vyro / Acme") -> str:
    """Leave a finished clip behind, as a render would, and return its path."""
    folder = state.output_dir / "talk"
    folder.mkdir(exist_ok=True)
    clip = folder / "clip_01.mp4"
    clip.write_bytes(b"video")
    item = {
        "video_path": str(clip),
        "suggested_title": title,
        "start": 1.0,
        "end": 9.0,
        "reasons": ["open_question"],
        "campaign_url": "https://contentrewards.com/c/campaigns/abc",
        "compliance": {"checks": []},
    }
    kit = {"source": "talk.mp4", "title": "Talk", "client": "", "rendered_clips": [item]}
    kit["campaign"] = {"name": campaign} if campaign else None
    (folder / "publish_kit.json").write_text(json.dumps(kit), encoding="utf-8")
    return str(clip)


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(studio, "_PHONE_BIND", "127.0.0.1")
    monkeypatch.setattr(studio, "_lan_address", lambda: "127.0.0.1")
    monkeypatch.setattr(studio, "WRONG_KEY_WAIT_SEC", 0.05)
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "campaigns.csv").write_text(CAMPAIGNS, encoding="utf-8")
    state = studio.StudioState(tmp_path)
    server = studio.StudioServer(("127.0.0.1", 0), studio._make_handler(state))
    # Checking for shutdown often saves half a second per test.
    threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True).start()
    yield Client(server.server_port), state
    server.shutdown()
    server.server_close()


def test_page_needs_nothing_from_the_internet_and_keeps_both_themes(app) -> None:
    status, headers, raw = app[0].call("/")
    page = raw.decode("utf-8")
    assert status == 200 and headers["Content-Type"].startswith("text/html")
    assert not re.search(r"""(src|href)=["']https?:|@import|<link|url\(""", page)
    assert "color-scheme: light dark" in page and "light-dark(" in page
    # Subtitles end up inside value="...", so escaping has to cover quotes as well.
    assert """replace(/[&<>"']/g""" in page


def test_info_lists_only_active_campaigns_with_their_warning(app) -> None:
    info = app[0].json("/api/info")[1]
    assert [c["name"] for c in info["campaigns"]] == ["Vyro / Acme"]
    assert "Only 30%" in info["campaigns"][0]["warnings"][0]
    assert info["on_phone"] is False


@needs_pillow
def test_banner_preview_is_the_png_that_gets_burned_in(app) -> None:
    from PIL import Image

    status, headers, raw = app[0].call("/api/banner?text=Stop%20this%20%22mistake%22")
    assert status == 200 and headers["Content-Type"] == "image/png"
    assert Image.open(io.BytesIO(raw)).size == (1080, 1920)
    assert app[0].call("/api/banner?text=%20")[0] == 404


def test_trims_stay_within_three_seconds_and_inside_the_video() -> None:
    clip = ClipCandidate(1, 1.0, 21.0, 5.0, "", [], "")

    def trimmed(**shift) -> tuple[float, float]:
        out = studio._trim(clip, shift, video_length=22.0)
        return out.start, out.end

    assert trimmed(start=0.4, end=-1.5) == (1.4, 19.5)
    assert trimmed(start=99, end=-99) == (4.0, 18.0)
    assert trimmed(start=-3, end=3) == (0.0, 22.0)
    assert trimmed() == (1.0, 21.0)
    short = ClipCandidate(1, 0.0, 5.0, 0.0, "", [], "")
    assert studio._trim(short, {"start": 3, "end": -3}, 5.0) == short


def test_video_supports_the_byte_ranges_iphones_ask_for(app) -> None:
    client, state = app
    clip = state.output_dir / "talk" / "clip_01.mp4"
    clip.parent.mkdir()
    clip.write_bytes(bytes(range(256)) * 4)
    url = "/api/video?path=" + str(clip).replace("\\", "/")

    status, headers, raw = client.call(url, Range="bytes=0-1")
    assert (status, raw, headers["Content-Range"]) == (206, b"\x00\x01", "bytes 0-1/1024")
    assert headers["Accept-Ranges"] == "bytes" and headers["Content-Type"] == "video/mp4"
    status, headers, raw = client.call(url, Range="bytes=1000-")
    assert (status, len(raw), headers["Content-Range"]) == (206, 24, "bytes 1000-1023/1024")
    assert client.call(url, Range="bytes=-10")[2] == clip.read_bytes()[-10:]
    assert client.call(url, Range="bytes=5000-")[0] == 416
    status, headers, raw = client.call(url + "&download=1")
    assert status == 200 and raw == clip.read_bytes()
    assert headers["Content-Disposition"] == 'attachment; filename="talk_clip_01.mp4"'

    secret = state.root / "data" / "campaigns.csv"
    assert client.call(f"/api/video?path={secret}".replace("\\", "/"))[0] == 403


def test_other_websites_cannot_use_the_studio(app) -> None:
    client, _state = app
    evil = "http://evil.example"
    assert client.call("/api/analyze", {"source": "x"}, Origin=evil)[0] == 403
    assert client.call("/api/phone", {}, Origin=evil)[0] == 403
    # DNS rebinding: a page on evil.example that resolves to 127.0.0.1.
    assert client.call("/api/info", Host=f"evil.example:{client.port}")[0] == 403
    own = f"http://127.0.0.1:{client.port}"
    assert client.call("/api/analyze", {"source": ""}, Origin=own)[0] == 400


def test_phone_access_needs_the_key_and_stays_in_the_inbox(app, tmp_path: Path) -> None:
    client, state = app
    url = client.json("/api/phone", {})[1]["url"]
    assert client.json("/api/phone", {})[1]["url"] == url  # one phone port, one link
    port, key = re.fullmatch(r"http://127\.0\.0\.1:(\d+)/\?key=([0-9a-f]{16})", url).groups()
    phone = Client(int(port))

    assert phone.call("/")[0] == 403
    assert phone.call("/?key=00000000")[0] == 403
    assert phone.call("/api/analyze", {"source": "x"})[0] == 403
    status, headers, _raw = phone.call(f"/?key={key}")
    assert (status, headers["Location"]) == (303, "/")
    cookie = headers["Set-Cookie"].split(";")[0]
    assert "HttpOnly" in headers["Set-Cookie"]

    assert phone.call("/", Cookie=cookie)[0] == 200
    assert phone.json("/api/info", Cookie=cookie)[1]["on_phone"] is True
    private = tmp_path / "private.mp4"
    private.write_bytes(b"x")
    status, reply = phone.json("/api/analyze", {"source": str(private)}, Cookie=cookie)
    assert status == 403 and "inbox" in reply["error"]
    allowed = state.inbox_dir / "ok.mp4"
    allowed.write_bytes(b"x")
    assert phone.call("/api/analyze", {"source": str(allowed)}, Cookie=cookie)[0] == 202


@pytest.mark.parametrize("body", [b"{broken", b"[1, 2]", {"source": "x", "top_n": "many"}])
def test_bad_requests_get_an_answer(app, body) -> None:
    status, reply = app[0].json("/api/analyze", body)
    assert status == 400 and reply["error"].startswith("Invalid request")


def test_every_answer_is_protected_and_only_the_own_script_may_run(app) -> None:
    client, _state = app
    raw = client.call("/")[2].decode("utf-8")
    (script,) = re.findall(r"<script[^>]*>(.*?)</script>", raw, re.S)
    digest = base64.b64encode(hashlib.sha256(script.encode()).digest()).decode()
    assert not re.search(r"<[a-z][^>]*\son[a-z]+=", raw)  # inline handlers would be blocked
    for path, code in (("/", 200), ("/api/info", 200), ("/nope", 404), ("/api/video?path=x", 403)):
        status, headers, _raw = client.call(path)
        rules = dict(rule.split(" ", 1) for rule in headers["Content-Security-Policy"].split("; "))
        assert status == code and rules["script-src"] == f"'sha256-{digest}'"
        assert rules["default-src"] == rules["frame-ancestors"] == "'none'"
        assert headers["X-Frame-Options"] == "DENY"
        assert headers["X-Content-Type-Options"] == "nosniff"
        assert headers["Referrer-Policy"] == "no-referrer"
        assert "Python" not in headers["Server"]
    assert client.call("/api/info")[1]["Cache-Control"] == "no-store"


def test_guessing_the_phone_key_is_slow_and_does_not_block_the_owner(app, monkeypatch) -> None:
    client, _state = app
    phone, cookie = _phone(client)
    monkeypatch.setattr(studio, "WRONG_KEY_WAIT_SEC", 0.3)
    guesses = [
        threading.Thread(target=phone.call, args=("/",), kwargs={"Cookie": f"studio_key=0000000{n}"})
        for n in range(4)
    ]
    started = time.monotonic()
    for guess in guesses:
        guess.start()
    assert phone.call("/api/helper", Cookie=cookie)[0] == 200
    owner_waited = time.monotonic() - started
    for guess in guesses:
        guess.join()
    assert time.monotonic() - started >= 1.2  # one after the other, however many come at once
    assert owner_waited < 0.9


def test_phone_access_can_be_switched_off(app) -> None:
    client, _state = app
    phone, old = _phone(client)
    assert phone.call("/", Cookie=old)[0] == 200
    assert client.json("/api/phone", {"off": True}) == (200, {"url": ""})
    with pytest.raises(OSError):
        phone.call("/", Cookie=old)
    phone, new = _phone(client)
    assert new != old and phone.call("/", Cookie=old)[0] == 403
    client.json("/api/phone", {"off": True})
    assert client.json("/api/phone", {"off": True})[0] == 200  # twice is fine


def _phone(client: Client) -> tuple[Client, str]:
    """Open phone access and return a signed-in phone and its cookie."""
    url = client.json("/api/phone", {})[1]["url"]
    port, key = re.search(r":(\d+)/\?key=(\w+)", url).groups()
    return Client(int(port)), f"studio_key={key}"


@pytest.mark.parametrize("trick", ["http:///../", "http://?/../../", "https://#/../../"])
def test_the_helper_cannot_be_tricked_into_opening_private_videos(app, tmp_path, monkeypatch, trick) -> None:
    client, state = app
    monkeypatch.setattr("clipping_engine.helper.has_ollama_model", lambda: False)  # saves its timeouts
    (tmp_path / "private.mp4").write_bytes(b"x")
    phone, cookie = _phone(client)
    up = "../" * (len(Path.cwd().parts) - 1)
    target = f"{trick}{up}{'/'.join((tmp_path / 'private.mp4').parts[1:])}"
    for text in (target, f"make 1 clip from {target}"):
        assert "job_id" not in phone.json("/api/helper", {"text": text}, Cookie=cookie)[1]
        assert "job_id" not in client.json("/api/helper", {"text": text})[1]
    # The server checks again, in case a sentence ever gets past the helper.
    wish = {"source": str(tmp_path / "private.mp4"), "count": 1}
    monkeypatch.setattr(studio, "reply", lambda text, facts: {"say": "", "make": dict(wish)})
    for who, headers in ((phone, {"Cookie": cookie}), (client, {})):
        assert who.json("/api/helper", {"text": "x"}, **headers)[0] == 400
    assert state.jobs == {}


def test_one_request_is_one_guess(app) -> None:
    client, _state = app
    phone, cookie = _phone(client)
    assert len(cookie) >= len("studio_key=") + 16
    many = "; ".join([f"studio_key={n:016x}" for n in range(2000)] + [cookie])
    assert phone.call("/", Cookie=many)[0] == 403
    assert phone.call("/", Cookie=f"other=1; {cookie}")[0] == 200


def test_network_addresses_are_refused_without_being_contacted(app, monkeypatch) -> None:
    client, _state = app
    phone, cookie = _phone(client)
    opened, real = [], Path.resolve

    def resolve(self: Path, strict: bool = False) -> Path:
        if "evil" not in str(self):
            return real(self, strict)
        opened.append(str(self))  # Windows would log in to that computer here
        return self

    monkeypatch.setattr(Path, "resolve", resolve)
    share = "//evil.example/share/x.mp4"
    assert client.call(f"/api/video?path={share}")[0] == 403
    assert client.json("/api/check", {"path": share})[0] == 400
    assert phone.json("/api/analyze", {"source": share}, Cookie=cookie)[0] == 403
    assert opened == []


def test_other_websites_cannot_trigger_anything(app) -> None:
    client, _state = app
    foreign = {"Sec-Fetch-Site": "cross-site"}
    assert client.call("/api/video?path=x", **foreign)[0] == 403
    assert client.call("/api/info", **foreign)[0] == 403
    assert client.call("/", **foreign)[0] == 200  # following a link to the Studio is fine
    assert client.call("/api/info", **{"Sec-Fetch-Site": "same-origin"})[0] == 200


def test_uploads_have_a_limit(app) -> None:
    status, reply = app[0].json("/api/client", b"{}", **{"Content-Length": "17000000"})
    assert status == 400 and "too large" in reply["error"]


@needs_pillow
def test_a_client_saved_in_the_studio_shows_up_everywhere(app) -> None:
    from PIL import Image

    client, _state = app
    out = io.BytesIO()
    Image.new("RGB", (330, 104), "#ff00ff").save(out, format="PNG")
    logo = "data:image/png;base64," + base64.b64encode(out.getvalue()).decode()
    assert client.json("/api/client", {"name": "Nord", "logo_file": logo}) == (200, {"client": "nord"})
    assert client.json("/api/client", {"name": "Nord", "box": "red"})[0] == 400
    assert client.json("/api/info")[1]["clients"]["nord"]["name"] == "Nord"
    raw = client.call("/api/banner?client=nord&text=Hi")[2]
    assert Image.open(io.BytesIO(raw)).getpixel((60, 430)) == (255, 0, 255, 255)
    assert client.call("/api/banner?client=nord&text=")[0] == 200  # the logo stays without a banner
    assert client.call("/api/client/preview?client=nord")[1]["Content-Type"] == "image/png"


def test_channel_problems_reach_the_page(app, monkeypatch) -> None:
    client, state = app
    form = {"name": "Nord", "channel": "@nord"}
    if not has_pillow():
        pytest.skip("Pillow not installed")

    def offline(link: str) -> str:
        raise RuntimeError("Unable to download API page")

    monkeypatch.setattr(studio, "find_channel", offline)
    status, reply = client.json("/api/client", form)
    assert status == 502 and "Unable to download" in reply["error"]
    assert client.json("/api/info")[1]["clients"] == {}  # nothing half-saved

    video = {"id": "abcdefghijk", "title": "Episode 1", "link": "", "published": "2026-12-24T10:00:00+00:00"}
    monkeypatch.setattr(studio, "find_channel", lambda link: "UC" + "a" * 22)
    monkeypatch.setattr("clipping_engine.channels.latest_videos", lambda channel_id: [video])
    assert client.json("/api/client", form) == (200, {"client": "nord"})
    nord = client.json("/api/info")[1]["clients"]["nord"]
    assert nord["watch"]["newest"]["title"] == "Episode 1" and nord["folder"].endswith("nord")

    started = []
    monkeypatch.setattr(state, "clip_channel_video", lambda *a, **k: started.append((a, k)) or "job")
    assert client.json("/api/client/newest", {"client": "nord"}) == (202, {"job_id": "job"})
    assert started == [(("nord", video), {"patient": False})]  # someone is watching, so no quiet retries
    assert client.json("/api/client/newest", {"client": "../nord"})[0] == 400


def test_from_posting_to_results(app, monkeypatch) -> None:
    client, state = app
    path = _rendered(state)
    ask = {"path": path, "platform": "TikTok", "text": "My clip"}
    assert not all(line["ok"] for line in client.json("/api/check", ask)[1]["lines"])
    ask["text"] = "#ad My clip #acme @acme"
    assert all(line["ok"] for line in client.json("/api/check", ask)[1]["lines"])
    client.json("/api/settings", {"ad_label": "Anzeige #ad"})
    assert "Anzeige" in client.json("/api/check", ask)[1]["lines"][0]["text"]

    client.json("/api/posted", {"path": path, "platform": "TikTok"})
    (post,) = client.json("/api/results")[1]["posts"]
    assert client.json("/api/results", {"id": post["id"], "remove": True})[1]["posts"] == []
    assert state.notifier.data["due"] == []  # no reminder for something that was never posted

    client.json("/api/posted", {"path": path, "platform": "TikTok"})
    (post,) = client.json("/api/results")[1]["posts"]
    numbers = {"id": post["id"], "views": 1200, "payout_usd": 2.4, "post_url": "https://x/1"}
    view = client.json("/api/results", numbers)[1]
    assert (view["clips"], view["views"], view["earned"]) == (1, 1200, 2.4)

    def excel_has_it_open(*args, **kwargs) -> None:
        raise PermissionError(13, "denied", "metrics.tmp", None, "data/metrics.csv")

    monkeypatch.setattr("clipping_engine.ledger.save_row", excel_has_it_open)
    status, reply = client.json("/api/results", {**numbers, "views": 9999})
    assert status == 409 and "Close metrics.csv in Excel" in reply["error"]
    assert client.json("/api/results")[1]["posts"][0]["views"] == 1200

    zip_path = client.json("/api/review", {"slug": "talk"})[1]["path"].replace("\\", "/")
    status, headers, raw = client.call(f"/api/video?path={zip_path}&download=1")
    assert status == 200 and raw[:2] == b"PK" and "review.zip" in headers["Content-Disposition"]


@pytest.mark.parametrize("route", ["/api/check", "/api/posted"])
def test_only_finished_clips_can_be_posted(app, route: str) -> None:
    client, state = app
    _rendered(state)
    outside = state.data_dir / "campaigns.csv"
    for path in ("", str(outside), str(state.output_dir / "talk" / "publish_kit.json")):
        assert client.json(route, {"path": path, "platform": "TikTok"})[0] == 400
    assert state.ledger.posts == []


def test_clips_are_found_by_their_folder_name_only(app) -> None:
    client, state = app
    _rendered(state)
    assert client.json("/api/kit?slug=talk")[1]["clips"][0]["suggested_title"] == "My clip"
    (state.root / "publish_kit.json").write_text('{"rendered_clips": []}', encoding="utf-8")
    for slug in ("", "..", "../output/talk", "talk/", "nope"):
        assert client.call("/api/kit?slug=" + slug)[0] == 404
        assert client.json("/api/review", {"slug": slug})[0] == 400


@needs_ffmpeg
def test_one_sentence_to_the_helper_makes_a_finished_clip(app) -> None:
    client, state = app
    _talk(state.inbox_dir)
    client.json("/api/settings", {"campaign": "Vyro / Acme", "layout": "crop", "burn_captions": False})
    (step,) = client.json("/api/helper")[1]["todo"]
    assert step["buttons"][0]["ask"] == "Make clips from talk.mp4"

    answer = client.json("/api/helper", {"text": "make 1 clip from talk.mp4"})[1]
    done = client.finish(answer["job_id"])
    assert done["status"] == "done", done["message"]
    (clip,) = done["result"]["rendered"]
    assert clip["layout"] == "crop" and clip["post_caption"].startswith("#ad ")
    assert 6.0 <= clip["duration"] <= 9.5  # the campaign's own limits
    assert client.json("/api/helper")[1]["todo"][0]["say"] == "1 clip is ready to post."
    assert client.json("/api/notifications")[1]["items"][0]["title"] == "1 clip is ready"


def test_a_failed_job_raises_an_alert_without_telling_the_push_service_why(app, monkeypatch) -> None:
    client, state = app
    pushed = []
    monkeypatch.setattr(state.notifier, "_push", lambda topic, item: pushed.append(item["body"]))
    client.json("/api/notifications", {"phone": True})
    (state.inbox_dir / "broken.mp4").write_bytes(b"not a video")
    answer = client.json("/api/helper", {"text": "make clips"})[1]
    assert client.finish(answer["job_id"])["status"] == "error"
    for _ in range(50):
        if pushed:
            break
        time.sleep(0.05)
    item = client.json("/api/notifications")[1]["items"][0]
    assert item["title"] == "Could not make clips from broken.mp4" and len(item["body"]) > 10
    assert pushed == ["Open the Studio to see why."]


def test_new_inbox_videos_start_once_and_only_when_complete(app, monkeypatch) -> None:
    _client, state = app
    started = []
    state.change_settings({"auto_clips": True})
    monkeypatch.setattr(state, "make_clips", lambda source, count: started.append(Path(source).name))
    video = state.inbox_dir / "talk.mp4"
    video.write_bytes(b"1")
    (state.inbox_dir / "talk.vtt").write_text("WEBVTT", encoding="utf-8")
    state.check_inbox()
    video.write_bytes(b"123")  # still being copied
    state.check_inbox()
    assert started == []
    for _ in range(3):
        state.check_inbox()
    assert started == ["talk.mp4"]
    done = state.output_dir / "second"
    done.mkdir()
    second = state.inbox_dir / "Second.mp4"
    second.write_bytes(b"1")
    (done / "publish_kit.json").write_text("{}", encoding="utf-8")
    for _ in range(3):
        state.check_inbox()
    assert started == ["talk.mp4"]  # it already has clips
    second.write_bytes(b"another video with the same name")
    later = time.time() + 5
    os.utime(second, (later, later))
    for _ in range(3):
        state.check_inbox()
    assert started == ["talk.mp4", "Second.mp4"]


def test_only_one_video_is_worked_on_at_a_time(app) -> None:
    client, state = app
    running, most = [], []

    def work(say) -> int:
        running.append(1)
        most.append(len(running))
        time.sleep(0.1)
        running.pop()
        return 7

    jobs = [state.start_job("Starting", work) for _ in range(3)]
    assert [client.finish(job)["result"] for job in jobs] == [7, 7, 7]
    assert max(most) == 1


def test_unknown_campaign_is_refused_before_any_work(app) -> None:
    status, reply = app[0].json("/api/analyze", {"source": "x", "campaign": "Nope"})
    assert status == 400 and "Vyro / Acme" in reply["error"]
    assert app[1].jobs == {}


def test_starting_twice_points_to_the_running_studio(app, tmp_path: Path, capsys) -> None:
    studio.start_studio(tmp_path, port=app[0].port, open_browser=False)
    assert "already running" in capsys.readouterr().out


@needs_ffmpeg
def test_analyze_trim_and_render_with_a_campaign(app) -> None:
    client, state = app
    source = _talk(state.inbox_dir)
    request = {"source": str(source), "campaign": "Vyro / Acme", "top_n": 1}
    started = client.json("/api/analyze", request)[1]
    found = client.finish(started["job_id"])
    assert found["status"] == "done", found["message"]
    assert found["result"]["limits"] == [6.0, 9.0]
    clip = found["result"]["candidates"][0]

    status, headers, jpeg = client.call(
        f"/api/frame?session={started['session_id']}&t={clip['start']}"
    )
    assert status == 200 and headers["Content-Type"] == "image/jpeg" and jpeg[:2] == b"\xff\xd8"
    assert client.call("/api/frame?session=none&t=1")[0] == 404

    job = client.json(
        "/api/render",
        {
            "session_id": started["session_id"],
            "ranks": [clip["rank"]],
            "banners": {str(clip["rank"]): "My banner"},
            "trims": {str(clip["rank"]): {"start": 0.5, "end": -0.5}},
            "layout": "crop",
        },
    )[1]
    done = client.finish(job["job_id"])
    assert done["status"] == "done", done["message"]
    item = done["result"]["rendered"][0]
    assert item["start"] == pytest.approx(clip["start"] + 0.5)
    assert item["end"] == pytest.approx(clip["end"] - 0.5)
    assert item["post_caption"] == "#ad My banner\nCredit @acme\n#acme"
    assert any("Only 30%" in w for w in item["compliance"]["warnings"])
    kit = json.loads((state.output_dir / "talk" / "publish_kit.json").read_text(encoding="utf-8"))
    assert kit["campaign"]["name"] == "Vyro / Acme"


def test_board_alerts_and_submission_reminder(app) -> None:
    client, state = app
    empty = client.json("/api/board")[1]
    assert (empty["offers"], empty["updated"]) == ([], 0.0)
    offer = {
        "id": "abc",
        "url": "https://contentrewards.com/c/campaigns/abc",
        "name": "Podcast",
        "rate_usd": 1.5,
        "left_pct": 80.0,
    }
    state.board.state["offers"] = [offer]
    assert client.json("/api/board/use", {"id": "abc"})[1] == {
        "campaign": "Content Rewards / Podcast"
    }
    names = [c["name"] for c in client.json("/api/info")[1]["campaigns"]]
    assert names == ["Vyro / Acme", "Content Rewards / Podcast"]
    assert client.json("/api/board/use", {"id": "gone"})[0] == 400

    before = time.time()
    clip = {"path": _rendered(state), "platform": "TikTok"}
    submit_by = client.json("/api/posted", clip)[1]["submit_by"]
    assert submit_by == pytest.approx(before + 1800, abs=5)
    (at, category, title, _body, url), later = state.notifier.data["due"]
    assert (category, title) == ("deadline", "10 minutes left to submit your TikTok link: My clip")
    assert url == "https://contentrewards.com/c/campaigns/abc"
    assert at == pytest.approx(before + 1200, abs=5)
    assert later[1:3] == ["result", "How did it do on TikTok? My clip"]
    assert later[0] == pytest.approx(before + 3 * 86400, abs=5)
    state.notifier.send_due(at)
    view = client.json("/api/notifications")[1]
    assert view["unread"] == 1 and set(view["categories"]) == {
        "campaign",
        "budget",
        "clip",
        "deadline",
        "result",
    }
    changed = client.json("/api/notifications", {"read": True, "muted": ["clip"]})[1]
    assert (changed["unread"], changed["muted"]) == (0, ["clip"])


def test_settings_are_checked_remembered_and_shared(app, tmp_path: Path) -> None:
    client, _state = app
    assert client.json("/api/info")[1]["settings"] == studio.SETTINGS
    saved = client.json("/api/settings", {"look": "night", "vignette": True, "top_n": 8})[1]
    assert (saved["look"], saved["vignette"], saved["top_n"], saved["layout"]) == ("night", True, 8, "blur")
    assert b'<html lang="en" data-look="night">' in client.call("/")[2]
    assert studio.StudioState(tmp_path).settings == saved  # a restart keeps them

    for bad in ({"look": '"><script>'}, {"nope": 1}, {"vignette": "yes"}, {"top_n": True}):
        assert client.json("/api/settings", bad)[0] == 400
    assert studio.StudioState(tmp_path).settings == saved
    (tmp_path / "work" / "settings.json").write_text('{"look": "neon"}', encoding="utf-8")
    assert studio.StudioState(tmp_path).settings == studio.SETTINGS


def test_test_alert_arrives_even_when_its_category_is_off(app) -> None:
    client, _state = app
    client.json("/api/notifications", {"muted": ["clip"]})
    view = client.json("/api/notifications", {"test": True})[1]
    assert [item["title"] for item in view["items"]] == ["Test alert"]
