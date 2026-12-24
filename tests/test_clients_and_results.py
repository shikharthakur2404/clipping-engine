"""Client looks, the check before posting, and results that teach the hook scorer."""

from __future__ import annotations

import base64
import io
import json
import re
import shutil
import zipfile
from pathlib import Path

import pytest

from clipping_engine.brand import Brand, fonts, load_brands, logo_spot, save_brand
from clipping_engine.compliance import Campaign, post_caption
from clipping_engine.feedback import load_hook_weights
from clipping_engine.ledger import Ledger, check_post
from clipping_engine.overlays import (
    _caption_png,
    has_pillow,
    render_hook_banner_png,
    render_style_preview,
)
from clipping_engine.review import build_review
from clipping_engine.sheets import read_rows, save_row

needs_pillow = pytest.mark.skipif(not has_pillow(), reason="Pillow not installed")
FONTS = ["", *fonts()]


def upload(data: bytes) -> str:
    """Pack a file the way the browser sends it."""
    return "data:application/octet-stream;base64," + base64.b64encode(data).decode()


def picture(kind: str = "PNG") -> str:
    from PIL import Image

    out = io.BytesIO()
    Image.new("RGB", (660, 208), "#ff00ff").save(out, format=kind)
    return upload(out.getvalue())


# ---------------------------------------------------------------- client looks


@needs_pillow
def test_a_client_can_be_saved_changed_and_moved_to_another_computer(tmp_path: Path) -> None:
    here, there = tmp_path / "windows", tmp_path / "mac"
    first = save_brand(
        here,
        {"name": "  Nord  Podcast ", "highlight": "#8be0b4", "logo_file": picture()},
    )
    assert (first.name, first.slug) == ("Nord Podcast", "nord-podcast")
    again = save_brand(here, {"name": "Nord Podcast", "box": "#102030", "corner": "top-right"})
    assert (again.highlight, again.box, again.logo) == ("#8be0b4", "#102030", first.logo)

    saved = json.loads((here / "clients/nord-podcast/brand.json").read_text(encoding="utf-8"))
    assert re.fullmatch(r"logo-[0-9a-f]{10}\.png", saved["logo"])  # no folder of this computer
    there.mkdir()
    shutil.move(str(here / "clients"), str(there / "clients"))
    moved = load_brands(there)["nord-podcast"]
    assert Path(moved.logo).is_file() and Path(moved.logo).is_relative_to(there)


@needs_pillow
@pytest.mark.parametrize(
    "bad",
    [
        {"name": " !? "},
        {"highlight": "red;}</style>"},
        {"corner": "middle"},
        {"font": "C:/Windows/win.ini"},
        {"logo_file": "data:image/png;base64,AAAA"},
        {"logo_file": "not base64 %%%"},
        {"font_file": upload(b"not a font")},
    ],
)
def test_bad_client_input_is_refused(tmp_path: Path, bad: dict) -> None:
    with pytest.raises(ValueError):
        save_brand(tmp_path, {"name": "Nord", **bad})
    assert load_brands(tmp_path) == {}


@needs_pillow
def test_only_plain_picture_formats_are_opened(tmp_path: Path) -> None:
    # BMP is harmless, but the same open door would let in PostScript, which runs Ghostscript.
    with pytest.raises(ValueError, match="PNG or JPG"):
        save_brand(tmp_path, {"name": "Nord", "logo_file": picture("BMP")})
    assert save_brand(tmp_path, {"name": "Nord", "logo_file": picture("JPEG")}).logo


@needs_pillow
def test_one_damaged_client_does_not_hide_the_others(tmp_path: Path, capsys) -> None:
    save_brand(tmp_path, {"name": "Good"})
    save_brand(tmp_path, {"name": "Bad"})
    (tmp_path / "clients" / "bad" / "brand.json").write_text("{broken", encoding="utf-8")
    assert list(load_brands(tmp_path)) == ["good"]
    assert "damaged" in capsys.readouterr().out


@needs_pillow
@pytest.mark.parametrize("font", FONTS)
def test_long_words_stay_inside_the_frame_in_every_font(tmp_path: Path, font: str) -> None:
    from PIL import Image

    brand = Brand(font=font)
    for text in ("W" * 26, "Die Geschwindigkeitsbegrenzung kostet dich 5000 Euro im Jahr"):
        banner = render_hook_banner_png(text, tmp_path / "banner.png", brand)
        left, _top, right, bottom = Image.open(banner).getbbox()
        assert left >= 40 and right <= 1041
        assert bottom <= 420  # where the logo starts
    word = "GESCHWINDIGKEITSBEGRENZUNG"
    caption = _caption_png(("DIE", word, "KOSTET"), 1, "#ffffff", fonts().get(font, ""))
    left, _top, right, _bottom = Image.open(io.BytesIO(caption)).getbbox()
    assert left >= 40 and right <= 1040


@needs_pillow
@pytest.mark.parametrize(
    ("corner", "spot"),
    [("top-left", (48, 420)), ("top-right", (702, 420)), ("above-captions", (375, 1230))],
)
def test_the_logo_sits_where_apps_and_captions_leave_room(
    tmp_path: Path, corner: str, spot: tuple[int, int]
) -> None:
    from PIL import Image

    brand = save_brand(tmp_path, {"name": "Nord", "corner": corner, "logo_file": picture()})
    assert logo_spot(brand) == spot
    small = Image.open(io.BytesIO(render_style_preview(brand)))  # half size
    assert small.getpixel((spot[0] // 2 + 20, spot[1] // 2 + 20)) == (255, 0, 255)


# ---------------------------------------------------------------- the check before posting

CLIP = {
    "source": "talk.mp4",
    "start": 10.0,
    "end": 30.0,
    "suggested_title": "My hook",
    "reasons": ["open_question", "weak_opener_penalty"],
    "compliance": {"checks": [{"name": "aspect", "ok": True, "detail": "9:16"}]},
}
OFFER = {"platforms": ["TikTok", "YouTube"], "by_country": False}


def campaign(**changes) -> Campaign:
    values = {
        "name": "Vyro / Acme",
        "cpm_usd": "2",
        "pool_remaining_pct": 90.0,
        "min_sec": None,
        "max_sec": None,
        "required_hashtags": ["#ad", "#acme"],
        "credit_note": "Credit @acme",
        "brief_rules": "",
        "warnings": [],
    }
    return Campaign(**{**values, **changes})


def problems(text: str, platform: str = "TikTok", **changes) -> list[str]:
    values = {"clip": CLIP, "campaign": campaign(), "offer": OFFER, "earlier": [], **changes}
    lines = check_post(
        values["clip"],
        platform,
        text,
        values["campaign"],
        values["offer"],
        values["earlier"],
        german=values.get("german", False),
    )
    return [line["text"] for line in lines if not line["ok"]]


def test_the_ready_made_post_text_passes_its_own_check() -> None:
    english = post_caption("My hook", campaign())
    german = post_caption("My hook", campaign(), "Anzeige #ad")
    assert english == "#ad My hook\nCredit @acme\n#acme"
    assert german == "Anzeige #ad My hook\nCredit @acme\n#acme"
    assert problems(english) == [] and problems(german, german=True) == []


def test_the_ad_label_has_to_be_seen_and_in_the_right_language() -> None:
    for buried in ("My hook\n#ad #acme @acme", "My hook #ad @acme #acme"):
        (hidden,) = problems(buried)
        assert "Start the text" in hidden
    assert problems("*Anzeige* My hook @acme #acme #ad", german=True) == []
    missing = problems("My hook @acme #acme")
    assert len(missing) == 1  # not a second line about the missing hashtag #ad
    assert "#adventure" not in "".join(problems("#adventure @acme #acme"))
    assert len(problems("#adventure @acme #acme")) == 1
    (english,) = problems("#ad My hook @acme #acme", german=True)
    assert "Anzeige" in english


def test_what_the_campaign_asks_for_is_checked() -> None:
    assert problems("#ad My hook") == ["The campaign also wants: #acme @acme"]
    good = "#ad My hook @acme #acme"
    (wrong_app,) = problems(good, platform="Instagram")
    assert "TikTok, YouTube" in wrong_app
    (countries,) = problems(good, offer={**OFFER, "by_country": True})
    assert "countries" in countries
    (stopped,) = problems(good, campaign=campaign(warnings=["It stopped accepting clips."]))
    assert "nothing" in stopped
    failed = {"checks": [{"name": "duration", "ok": False, "detail": "61 s"}]}
    (video,) = problems(good, clip={**CLIP, "compliance": failed})
    assert "duration" in video


def test_a_moment_is_not_posted_twice() -> None:
    good = "#ad My hook @acme #acme"
    post = {**CLIP, "start": 12.0, "end": 33.0, "platform": "TikTok", "campaign": "", "at": 0.0}
    (again,) = problems(good, earlier=[post])
    assert "already posted" in again
    assert problems(good, platform="YouTube", earlier=[post]) == []
    (elsewhere,) = problems(good, platform="YouTube", earlier=[{**post, "campaign": "Whop / Other"}])
    assert "Whop / Other" in elsewhere
    assert problems(good, earlier=[{**post, "start": 25.0, "end": 45.0}]) == []  # mostly new
    assert problems(good, earlier=[{**post, "source": "other.mp4"}]) == []
    own = check_post(CLIP, "TikTok", "anything", None, None, [])
    assert [line["ok"] for line in own] == [True]  # no campaign, so only reuse is checked


# ---------------------------------------------------------------- results


def test_results_reach_the_sheet_once_and_teach_the_scorer(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path)
    for index in range(6):
        hook = "open_question" if index < 3 else "numeric_anchor"
        clip = {**CLIP, "suggested_title": f"=Clip {index}", "reasons": [hook, "weak_opener_penalty"]}
        post = ledger.add(clip, "TikTok", "Vyro / Acme")
        ledger.save_result(post["id"], "", 50_000 if index < 3 else 40, 80.5 if index < 3 else 0.0)
    ledger.save_result(post["id"], "https://x/1", 60, 0.25)  # corrected later

    rows = [row for _line, row in read_rows(tmp_path / "data" / "metrics.csv")]
    assert len(rows) == 6
    assert (rows[5]["views"], rows[5]["payout_usd"], rows[5]["post_url"]) == ("60", "0.25", "https://x/1")
    assert rows[0]["clip_title"] == "=Clip 0" and rows[0]["hook_type"] == "open_question"
    assert re.fullmatch(r"\d{4}-W\d\d", rows[0]["week"])
    raw = (tmp_path / "data" / "metrics.csv").read_text(encoding="utf-8")
    assert "'=Clip 0" in raw  # a title must not run as a formula in Excel

    view = Ledger(tmp_path).view()  # after a restart
    assert (view["clips"], view["views"], view["earned"]) == (6, 150_140, 241.75)
    assert [hook["tag"] for hook in view["hooks"]] == ["open_question", "numeric_anchor"]
    weights = load_hook_weights(tmp_path / "data" / "hook_weights.json")
    assert weights["open_question"] > 1 > weights["numeric_anchor"]


def test_mistakes_can_be_undone_and_bad_numbers_are_refused(tmp_path: Path) -> None:
    ledger = Ledger(tmp_path)
    post = ledger.add(CLIP, "TikTok", "")
    for args in ((post["id"], "", -1, 0.0), (post["id"], "", 1, -0.5), ("nope", "", 1, 1.0)):
        with pytest.raises(ValueError):
            ledger.save_result(*args)
    with pytest.raises(ValueError):
        ledger.add(CLIP, "Myspace", "")
    assert not (tmp_path / "data" / "metrics.csv").exists()
    assert ledger.remove(post["id"]) == post and Ledger(tmp_path).posts == []

    counted = ledger.add(CLIP, "TikTok", "")
    ledger.save_result(counted["id"], "", 10, 0.0)
    with pytest.raises(ValueError):
        ledger.remove(counted["id"])


def test_a_damaged_list_of_posts_is_kept_aside(tmp_path: Path) -> None:
    (tmp_path / "work").mkdir()
    (tmp_path / "work" / "posted.json").write_text('[{"id": "1"', encoding="utf-8")
    assert Ledger(tmp_path).posts == []
    assert (tmp_path / "work" / "posted.damaged").read_text(encoding="utf-8") == '[{"id": "1"'


def test_updating_a_row_keeps_the_rest_of_an_excel_sheet(tmp_path: Path) -> None:
    sheet = tmp_path / "metrics.csv"
    before = "views;notes;mine;payout_usd\r\n5;a;Grüße;1,50\r\n7;b;=1+1;2,00\r\n"
    sheet.write_bytes(b"\xef\xbb\xbf" + before.encode())
    save_row(sheet, {"notes": "b", "views": "900", "payout_usd": "3.25"}, key="notes")
    save_row(sheet, {"notes": "@c", "views": "1"}, key="notes")
    save_row(sheet, {"notes": "@c", "views": "2"}, key="notes")
    assert sheet.read_bytes() == b"\xef\xbb\xbf" + (
        "views;notes;mine;payout_usd\r\n5;a;Grüße;1,50\r\n900;b;=1+1;3,25\r\n2;'@c;;\r\n"
    ).encode()
    assert [row["notes"] for _line, row in read_rows(sheet)] == ["a", "b", "@c"]

    emptied = tmp_path / "empty.csv"
    emptied.write_bytes(b"")
    save_row(emptied, {"a": "1"}, columns="a,b")
    assert emptied.read_text(encoding="utf-8") == "a,b\n1,\n"


# ---------------------------------------------------------------- review page


@needs_pillow
def test_the_review_page_works_offline_and_escapes_titles(tmp_path: Path) -> None:
    brand = save_brand(tmp_path, {"name": "Nord & Co", "logo_file": picture()})
    video = tmp_path / "clip_01.mp4"
    video.write_bytes(b"video")
    title = '"><script>alert(1)</script> {braces}'
    clips = [{"suggested_title": title, "video_path": str(video)}]
    with zipfile.ZipFile(build_review(clips, brand, tmp_path)) as bundle:
        assert sorted(bundle.namelist()) == ["clips/clip_01.mp4", "clips/index.html", "clips/logo.png"]
        assert bundle.read("clips/clip_01.mp4") == b"video"
        page = bundle.read("clips/index.html").decode("utf-8")
    assert "Clips for Nord &amp; Co" in page and "<script>alert" not in page
    assert not re.search(r"https?://", page)
