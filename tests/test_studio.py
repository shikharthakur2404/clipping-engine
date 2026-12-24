"""Web Studio: campaigns, trims, previews, phone playback and who is allowed in."""

from __future__ import annotations

import http.client
import io
import json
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


@pytest.fixture
def app(tmp_path: Path, monkeypatch: pytest.MonkeyPatch):
    monkeypatch.setattr(studio, "_PHONE_BIND", "127.0.0.1")
    monkeypatch.setattr(studio, "_lan_address", lambda: "127.0.0.1")
    (tmp_path / "data").mkdir()
    (tmp_path / "data" / "campaigns.csv").write_text(CAMPAIGNS, encoding="utf-8")
    state = studio.StudioState(tmp_path)
    server = studio.StudioServer(("127.0.0.1", 0), studio._make_handler(state))
    threading.Thread(target=server.serve_forever, daemon=True).start()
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
    port, key = re.fullmatch(r"http://127\.0\.0\.1:(\d+)/\?key=([0-9a-f]{8})", url).groups()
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
    assert phone.call("/api/analyze", {"source": str(allowed)}, Cookie=cookie)[0] == 202


@pytest.mark.parametrize("body", [b"{broken", b"[1, 2]", {"source": "x", "top_n": "many"}])
def test_bad_requests_get_an_answer(app, body) -> None:
    status, reply = app[0].json("/api/analyze", body)
    assert status == 400 and reply["error"].startswith("Invalid request")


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
    source = state.inbox_dir / "talk.mp4"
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
    assert item["post_caption"] == "My banner\nCredit @acme\n#ad #acme"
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
    posted = {"title": "My clip", "url": "javascript:alert(1)"}
    submit_by = client.json("/api/posted", posted)[1]["submit_by"]
    assert submit_by == pytest.approx(before + 1800, abs=5)
    at, category, title, _body, url = state.notifier.data["due"][0]
    assert (category, title, url) == ("deadline", "10 minutes left to submit: My clip", "")
    assert at == pytest.approx(before + 1200, abs=5)
    state.notifier.send_due(at)
    view = client.json("/api/notifications")[1]
    assert view["unread"] == 1 and set(view["categories"]) == {
        "campaign",
        "budget",
        "clip",
        "deadline",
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
