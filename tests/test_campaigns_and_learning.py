"""Campaign briefs from data/campaigns.csv and hook weights learned from data/metrics.csv."""

from __future__ import annotations

import json
import shutil
import subprocess
from pathlib import Path

import pytest

from clipping_engine import cli, feedback
from clipping_engine.compliance import clip_limits, find_campaign, load_campaigns, post_caption
from clipping_engine.feedback import PostedClip
from clipping_engine.jumps import TimeRange, compacted_duration, keep_min_duration
from clipping_engine.sheets import parse_number

HEADER = (
    "platform,creator_or_brand,niche,cpm_usd,min_views,clip_cap_usd,pool_remaining_pct,"
    "source_url_or_path,brief_rules,min_sec,max_sec,required_hashtags,credit_note,status\n"
)


def _campaigns(tmp_path: Path, *rows: str, header: str = HEADER) -> Path:
    path = tmp_path / "data" / "campaigns.csv"
    path.parent.mkdir(exist_ok=True)
    path.write_text(
        header + "\n".join(rows) + "\n", encoding="utf-8-sig"
    )  # BOM, as Excel writes it
    return path


def test_active_campaigns_carry_their_brief(tmp_path: Path) -> None:
    csv_path = _campaigns(
        tmp_path,
        'Vyro,Acme,Fun,1.50,5000,500,25,https://x,"No watermarks",15,45,"ad, #acme #fyp",Credit @acme,active',
        "Whop,Old,Fun,1,1,1,80,https://x,,,,,,closed",
        "Whop,Demo,Fun,1,1,1,80,https://x,,,,,,template",
    )
    campaigns = load_campaigns(csv_path)
    assert [c.name for c in campaigns] == ["Vyro / Acme"]
    acme = campaigns[0]
    assert (acme.min_sec, acme.max_sec) == (15.0, 45.0)
    assert acme.required_hashtags == ["#ad", "#acme", "#fyp"]
    assert len(acme.warnings) == 1 and "25%" in acme.warnings[0]
    assert post_caption("My hook", acme) == "#ad My hook\nCredit @acme\n#acme #fyp"


def test_pool_warning_starts_below_forty(tmp_path: Path) -> None:
    csv_path = _campaigns(
        tmp_path,
        "Vyro,A,,,,,39.9%,,,,,,,active",
        "Vyro,B,,,,,40,,,,,,,active",
        "Vyro,C,,,,,,,,,,,,active",
    )
    assert [bool(c.warnings) for c in load_campaigns(csv_path)] == [True, False, False]


def test_unreadable_brief_numbers_are_reported_not_guessed(tmp_path: Path) -> None:
    csv_path = _campaigns(
        tmp_path,
        'Vyro,A,,,,,80,,,"about 20",45,,,active',
        "Vyro,B,,,,,80,,,60,30,,,active",
    )
    first, second = load_campaigns(csv_path)
    assert first.min_sec is None and first.max_sec == 45.0
    assert "min_sec 'about 20'" in first.warnings[0]
    assert second.min_sec is None and second.max_sec is None
    assert "above max_sec" in second.warnings[0]


def test_files_saved_by_german_excel_load_like_any_other(tmp_path: Path) -> None:
    campaigns = tmp_path / "campaigns.csv"
    campaigns.write_bytes(
        "platform;creator_or_brand;cpm_usd;pool_remaining_pct;min_sec;status\r\n"
        "Vyro;Mád;1,50;39,5;20;active\r\n".encode("cp1252")
    )
    campaign = load_campaigns(campaigns)[0]
    assert (campaign.name, campaign.pool_remaining_pct, campaign.min_sec) == (
        "Vyro / Mád",
        39.5,
        20.0,
    )
    metrics = tmp_path / "metrics.csv"
    metrics.write_bytes(
        "views;payout_usd;hook_type\r\n12000;7,50;open_question\r\n".encode("cp1252")
    )
    assert feedback.load_metrics(metrics) == ([PostedClip(12000, 7.5, ["open_question"])], [])


def test_numbers_are_read_only_when_they_are_unambiguous() -> None:
    assert [parse_number(t) for t in ("1.50", "1,50", "45%", "$12", "1234.5")] == [
        1.5,
        1.5,
        45.0,
        12.0,
        1234.5,
    ]
    for unclear in ("1.234", "1,234", "12.345.678", "soon"):
        with pytest.raises(ValueError):
            parse_number(unclear)


def test_the_v02_csv_without_brief_columns_still_loads(tmp_path: Path) -> None:
    old = "platform,creator_or_brand,niche,cpm_usd,min_views,clip_cap_usd,pool_remaining_pct,source_url_or_path,brief_rules,status\n"
    campaign = load_campaigns(_campaigns(tmp_path, "Vyro,A,,1,1,1,80,x,rules,active", header=old))[
        0
    ]
    assert (campaign.min_sec, campaign.max_sec, campaign.required_hashtags) == (None, None, [])
    assert clip_limits(campaign) == (20.0, 58.0)
    assert load_campaigns(tmp_path / "missing.csv") == []


def test_find_campaign_needs_exactly_one_match(tmp_path: Path) -> None:
    campaigns = load_campaigns(
        _campaigns(
            tmp_path,
            "Vyro,Acme,,,,,,,,,,,,active",
            "Vyro,Acme Extra,,,,,,,,,,,,active",
            "Whop,Beta,,,,,,,,,,,,active",
        )
    )
    assert find_campaign(campaigns, "beta").name == "Whop / Beta"
    assert find_campaign(campaigns, "vyro / acme").name == "Vyro / Acme"  # exact name beats partial
    with pytest.raises(ValueError, match="matches 2 active campaigns"):
        find_campaign(campaigns, "acme")
    with pytest.raises(ValueError, match="Whop / Beta"):
        find_campaign(campaigns, "nope")


@pytest.mark.parametrize(
    ("min_sec", "max_sec", "expected"),
    [
        ("", "", (20.0, 58.0)),
        ("", "15", (7.5, 15.0)),
        ("60", "", (60.0, 90.0)),
        ("30", "40", (30.0, 40.0)),
    ],
)
def test_clip_limits_fill_the_missing_side(
    tmp_path: Path, min_sec: str, max_sec: str, expected: tuple[float, float]
) -> None:
    row = f"Vyro,A,,,,,,,,{min_sec},{max_sec},,,active"
    assert clip_limits(load_campaigns(_campaigns(tmp_path, row))[0]) == expected


def test_jump_cuts_stop_at_the_brief_minimum() -> None:
    # 20 s clip with gaps of 1, 3 and 0.5 s: only 15.5 s is speech.
    ranges = [TimeRange(0, 5), TimeRange(6, 10), TimeRange(13, 16), TimeRange(16.5, 20)]
    assert keep_min_duration(ranges, 0.0) == ranges
    kept = keep_min_duration(ranges, 16.5)
    assert kept == [TimeRange(0, 10), TimeRange(13, 20)]  # the shortest silences come back first
    assert compacted_duration(kept) == 17.0


@pytest.mark.skipif(shutil.which("ffmpeg") is None, reason="ffmpeg not installed")
def test_run_applies_the_campaign_to_clip_and_publish_kit(tmp_path: Path, capsys) -> None:
    _campaigns(tmp_path, 'Vyro,Acme,,2,,,30,,"No watermarks",9,12,#ad #acme,Credit @acme,active')
    source = tmp_path / "talk.mp4"
    # Speech-like tone with silences, so unchecked jump-cuts would shrink a 9 s clip to about 6 s.
    tone = "if(lt(mod(t,3),2),0.4,0)*sin(2*PI*300*t)"
    subprocess.run(
        [
            *["ffmpeg", "-v", "error", "-f", "lavfi", "-i", "color=c=navy:s=320x180:d=14:r=15"],
            *["-f", "lavfi", "-i", f"aevalsrc='{tone}':s=16000:d=14", "-c:v", "libx264"],
            *["-preset", "ultrafast", "-c:a", "aac", "-shortest", str(source)],
        ],
        check=True,
    )
    source.with_suffix(".vtt").write_text(
        "WEBVTT\n\n00:00:00.000 --> 00:00:09.000\nStop making this secret mistake with money.\n\n"
        "00:00:09.000 --> 00:00:13.500\nHere is the truth.\n",
        encoding="utf-8",
    )
    args = ["run", str(source), "--top-n", "1", "--skip-scenes", "--workdir", str(tmp_path)]
    assert cli.main([*args, "--campaign", "acme"]) == 0
    assert "Only 30% of the pool is left" in capsys.readouterr().out

    kit = json.loads(
        (tmp_path / "output" / "talk" / "publish_kit.json").read_text(encoding="utf-8")
    )
    clip = kit["rendered_clips"][0]
    assert kit["campaign"]["required_hashtags"] == ["#ad", "#acme"]
    assert clip["post_caption"].startswith("#ad ")
    assert clip["post_caption"].endswith("Credit @acme\n#acme")
    assert 9.0 <= clip["duration"] <= 12.0
    assert clip["compliance"]["passed"] is True
    window = next(c for c in clip["compliance"]["checks"] if c["name"] == "duration_window")
    assert "target 9-12s" in window["detail"]
    assert any("#ad #acme" in w for w in clip["compliance"]["warnings"])

    assert cli.main([*args, "--campaign", "unknown"]) == 2
    assert "Vyro / Acme" in capsys.readouterr().err


def test_metrics_rows_with_unclear_numbers_are_skipped_by_line(tmp_path: Path) -> None:
    csv_path = tmp_path / "metrics.csv"
    csv_path.write_text(
        "week,views,payout_usd,hook_type,notes\n"
        "W1,1000,2.50,contrarian_hook;open_question,\n"
        "W1,12.000,1,open_question,\n"
        "W1,,,Audio_Spike,\n"
        "W1,9,9,open_question,template_row\n",
        encoding="utf-8",
    )
    clips, warnings = feedback.load_metrics(csv_path)
    assert clips == [
        PostedClip(1000, 2.5, ["contrarian_hook", "open_question"]),
        PostedClip(0, 0.0, ["audio_spike"]),
    ]
    assert len(warnings) == 1 and "Line 3" in warnings[0]


def test_weights_follow_results_within_limits() -> None:
    clips = [PostedClip(50_000, 40.0, ["open_question"])] * 6 + [
        PostedClip(500, 0.0, ["action_hook"])
    ] * 6
    clips += [PostedClip(9_000_000, 5000.0, ["high_arousal"])]  # one viral fluke
    clips += [PostedClip(5_000, 1.0, ["my_own_label"])] * 4
    weights = {r.tag: r.weight for r in feedback.learn_hook_weights(clips)}
    assert 1.0 < weights["open_question"] <= 1.5
    assert 0.5 <= weights["action_hook"] < 1.0
    assert weights["high_arousal"] == 1.0  # fewer than MIN_CLIPS clips
    assert weights["my_own_label"] == 1.0  # not a tag the scorer knows
    assert feedback.learn_hook_weights([]) == []


def test_learn_command_saves_weights_that_run_can_load(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch, capsys
) -> None:
    monkeypatch.setattr(cli, "_project_root", lambda: tmp_path)
    data = tmp_path / "data"
    data.mkdir()
    metrics = data / "metrics.csv"
    metrics.write_text("views,payout_usd,hook_type,notes\n", encoding="utf-8")
    assert cli.main(["learn"]) == 0
    assert not (data / "hook_weights.json").exists()

    rows = (
        ["40000,20,open_question,"] * 4 + ["300,0,action_hook,"] * 4 + ["100,0,curiosity_number,"]
    )
    metrics.write_text(
        "views,payout_usd,hook_type,notes\n" + "\n".join(rows) + "\n", encoding="utf-8"
    )
    assert cli.main(["learn"]) == 0
    first = (data / "hook_weights.json").read_text(encoding="utf-8")
    assert cli.main(["learn"]) == 0  # same results in, same weights out
    assert (data / "hook_weights.json").read_text(encoding="utf-8") == first
    assert "curiosity_number" in capsys.readouterr().out

    weights = feedback.load_hook_weights(data / "hook_weights.json")
    assert weights["open_question"] > 1.0 > weights["action_hook"]
    assert "curiosity_number" not in weights
    assert cli.main(["status"]) == 0


def test_damaged_weights_say_how_to_fix_them(tmp_path: Path) -> None:
    path = tmp_path / "hook_weights.json"
    assert feedback.load_hook_weights(path) == {}
    path.write_text("<<<<<<< HEAD", encoding="utf-8")
    with pytest.raises(ValueError, match="clipengine learn"):
        feedback.load_hook_weights(path)
