"""Release 1 of docs/improvement-plan.md: reliable recommendations.

Next session vs best in forecast, already-started windows, overnight preferred
hours, expiry between refreshes, and the saved Mindarie replay.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import datetime, timedelta

import pytest

from custom_components.fishing_forecast.const import default_scoring_config
from custom_components.fishing_forecast.core import build_forecast, next_view_change, view_at
from custom_components.fishing_forecast.models import (
    ComponentScores,
    Confidence,
    FishingWindow,
    HourlyScore,
    rating_for,
)
from custom_components.fishing_forecast.profiles import scoring_config_for
from custom_components.fishing_forecast.scoring.windows import (
    best_windows,
    in_preferred_hours,
    recommend,
    summarise_days,
)
from custom_components.fishing_forecast.serialize import view_to_dict, window_to_dict
from custom_components.fishing_forecast.util import hhmm_local, local_date_of
from tests.conftest import utc

CFG = default_scoring_config()
PERTH = "Australia/Perth"
_H = timedelta(hours=1)


def _series(
    scores: list[float | None], start: datetime, confidence: Confidence = Confidence.FULL
) -> list[HourlyScore]:
    return [
        HourlyScore(
            time_utc=start + i * _H,
            components=ComponentScores(),
            weights_used={},
            score=s,
            rating=rating_for(s),
            confidence=confidence,
        )
        for i, s in enumerate(scores)
    ]


def _local(t: datetime) -> str:
    return hhmm_local(t, PERTH) or ""


# --------------------------------------------------------------------------- #
# Saved Mindarie replay (tests/fixtures, captured 2026-09-10)
# --------------------------------------------------------------------------- #

# Plan acceptance check: "In the saved Mindarie replay at 22:00, the 17:00-20:00
# session no longer appears as an upcoming recommendation." Reproduces on the
# default Beach & sport profile with a 05-21 preferred-hours range.
REPLAY_CFG = replace(scoring_config_for("beach_sport"), preferred_hours=(5, 21))
AT_10AM = utc(2026, 9, 10, 2)  # 10:00 Perth
AT_10PM = utc(2026, 9, 10, 14)  # 22:00 Perth


def _replay(mindarie, weather_payload, marine_fine_payload, marine_extended_payload, now):
    return build_forecast(
        mindarie,
        weather_payload,
        marine_fine_payload,
        marine_extended_payload,
        REPLAY_CFG,
        days=14,
        now_utc=now,
    )


def _is_17_to_20_on_10_sep(window: FishingWindow | None) -> bool:
    return (
        window is not None
        and local_date_of(window.start_utc, PERTH).isoformat() == "2026-09-10"
        and _local(window.start_utc) == "17:00"
        and _local(window.end_utc) == "20:00"
    )


def test_replay_17_to_20_is_todays_pick_in_the_morning(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    # Guard: the scenario is real — at 10:00 the 17:00-20:00 session is today's best.
    bundle = _replay(
        mindarie, weather_payload, marine_fine_payload, marine_extended_payload, AT_10AM
    )
    today = bundle.daily[0]
    assert today.date_local.isoformat() == "2026-09-10"
    assert _is_17_to_20_on_10_sep(today.best_window)


def test_replay_at_22_00_17_to_20_is_no_longer_upcoming(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    bundle = _replay(
        mindarie, weather_payload, marine_fine_payload, marine_extended_payload, AT_10PM
    )
    view = view_at(bundle, AT_10PM)

    for rec in (view.next_session, view.best_in_forecast):
        assert rec is not None
        assert rec.window.start_utc > AT_10PM
        assert not _is_17_to_20_on_10_sep(rec.window)
    for day in view.daily:
        assert not _is_17_to_20_on_10_sep(day.best_window)
        assert not _is_17_to_20_on_10_sep(day.second_window)

    # Today has no window left inside 05-21 -> the row says so; hourly is kept.
    today = view.daily[0]
    assert today.date_local.isoformat() == "2026-09-10"
    assert today.best_window is None
    assert today.no_remaining_window
    assert any(local_date_of(h.time_utc, PERTH) == today.date_local for h in bundle.hourly)


def test_replay_view_matches_a_fresh_build_at_the_same_instant(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    # A forecast generated at 10:00 and re-viewed at 22:00 (refresh delayed) gives
    # the same picks as one generated at 22:00: expiry doesn't wait for a refresh.
    old = _replay(mindarie, weather_payload, marine_fine_payload, marine_extended_payload, AT_10AM)
    new = _replay(mindarie, weather_payload, marine_fine_payload, marine_extended_payload, AT_10PM)
    late, fresh = view_at(old, AT_10PM), view_at(new, AT_10PM)
    assert late.next_session == fresh.next_session
    assert late.best_in_forecast == fresh.best_in_forecast
    assert late.daily == fresh.daily


def test_replay_next_session_is_earliest_fair_window(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    bundle = _replay(
        mindarie, weather_payload, marine_fine_payload, marine_extended_payload, AT_10AM
    )
    view = view_at(bundle, AT_10AM)
    assert view.next_session is not None
    nxt = view.next_session.window
    assert nxt.score >= 60
    earlier = [w for w in bundle.windows if AT_10AM < w.start_utc < nxt.start_utc]
    assert all(w.score < 60 for w in earlier)


def test_view_serialises_both_recommendations(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    import json

    bundle = _replay(
        mindarie, weather_payload, marine_fine_payload, marine_extended_payload, AT_10PM
    )
    out = view_to_dict(view_at(bundle, AT_10PM))
    json.dumps(out)
    assert out["timezone"] == PERTH
    assert out["generated"] == AT_10PM.isoformat()
    assert out["next_session"]["start"] >= AT_10PM.isoformat()
    assert out["next_session_message"] is None
    assert {"date", "start_local", "end_local", "ends_next_day", "confidence"} <= set(
        out["best_in_forecast"]
    )
    assert out["days"][0]["no_remaining_window"] is True


# --------------------------------------------------------------------------- #
# Preferred hours across midnight
# --------------------------------------------------------------------------- #


def test_in_preferred_hours_wraps_midnight() -> None:
    assert in_preferred_hours(22, (20, 4))
    assert in_preferred_hours(0, (20, 4))
    assert in_preferred_hours(4, (20, 4))
    assert not in_preferred_hours(5, (20, 4))
    assert not in_preferred_hours(19, (20, 4))
    assert in_preferred_hours(5, (5, 21)) and in_preferred_hours(21, (5, 21))
    assert not in_preferred_hours(22, (5, 21))


def test_overnight_preferred_hours_plan_example(mindarie) -> None:
    # Plan acceptance check: with 20:00-04:00, a 23:00-02:00 session qualifies
    # and a 03:00-06:00 session is excluded.
    cfg = replace(CFG, preferred_hours=(20, 4))
    start = utc(2026, 9, 12, 10)  # 18:00 Perth on the 12th, through 08:00 on the 13th
    hourly = _series([70.0] * 15, start)
    windows = best_windows(mindarie, hourly, cfg)
    spans = {(_local(w.start_utc), _local(w.end_utc)) for w in windows}
    assert ("23:00", "02:00") in spans
    assert ("03:00", "06:00") not in spans
    # Every accepted window's hours sit inside 20..23 / 0..4.
    assert spans == {(f"{h:02d}:00", f"{(h + 3) % 24:02d}:00") for h in (20, 21, 22, 23, 0, 1, 2)}


def test_overnight_session_grouped_by_start_date_with_next_day_end(mindarie) -> None:
    cfg = replace(CFG, preferred_hours=(20, 4))
    start = utc(2026, 9, 12, 10)  # 18:00 Perth, 12 Sep
    scores = [50.0] * 15
    scores[5:8] = [90.0, 95.0, 90.0]  # 23:00, 00:00, 01:00
    hourly = _series(scores, start)
    windows = best_windows(mindarie, hourly, cfg)
    best = windows[0]
    assert (_local(best.start_utc), _local(best.end_utc)) == ("23:00", "02:00")

    days = summarise_days(mindarie, hourly, windows, {}, cfg)
    by_date = {d.date_local.isoformat(): d for d in days}
    assert by_date["2026-09-12"].best_window == best  # grouped by its start date

    d = window_to_dict(best, PERTH)
    assert d is not None
    assert d["date"] == "2026-09-12"
    assert (d["start_local"], d["end_local"], d["ends_next_day"]) == ("23:00", "02:00", True)


def test_session_ending_at_midnight_is_not_next_day() -> None:
    w = FishingWindow(start_utc=utc(2026, 9, 12, 13), end_utc=utc(2026, 9, 12, 16), score=70)
    d = window_to_dict(w, PERTH)  # 21:00-00:00 Perth
    assert d is not None
    assert (d["start_local"], d["end_local"], d["ends_next_day"]) == ("21:00", "00:00", False)


# --------------------------------------------------------------------------- #
# Selection rules, expiry and underway
# --------------------------------------------------------------------------- #


def _w(start_h: int, score: float, conf: Confidence = Confidence.FULL) -> FishingWindow:
    s = utc(2026, 9, 12, start_h)
    return FishingWindow(start_utc=s, end_utc=s + 3 * _H, score=score, confidence=conf)


def test_next_session_is_earliest_fair_best_is_highest_full() -> None:
    windows = [_w(1, 55), _w(2, 62), _w(5, 75), _w(8, 90, Confidence.OUTLOOK)]
    now = utc(2026, 9, 12, 0)
    nxt, best, underway = recommend(windows, [], now, PERTH, 60.0)
    assert nxt is not None and nxt.window == windows[1]  # earliest >= 60
    assert best is not None and best.window == windows[2]  # full beats a higher outlook
    assert underway is None


def test_best_falls_back_to_outlook_when_nothing_is_full() -> None:
    windows = [_w(2, 62, Confidence.OUTLOOK), _w(5, 80, Confidence.OUTLOOK)]
    _, best, _ = recommend(windows, [], utc(2026, 9, 12, 0), PERTH, 60.0)
    assert best is not None
    assert best.window == windows[1]
    assert best.window.confidence is Confidence.OUTLOOK


def test_no_fair_window_means_no_next_session() -> None:
    windows = [_w(2, 40), _w(5, 59.9)]
    nxt, best, _ = recommend(windows, [], utc(2026, 9, 12, 0), PERTH, 60.0)
    assert nxt is None
    assert best is not None  # lower-rated options remain available


def test_started_windows_are_never_new_recommendations() -> None:
    windows = [_w(2, 95), _w(6, 70)]
    nxt, best, _ = recommend(windows, [], utc(2026, 9, 12, 2, 30), PERTH, 60.0)
    assert nxt is not None and nxt.window == windows[1]
    assert best is not None and best.window == windows[1]


def test_window_expires_when_payload_runs_out() -> None:
    windows = [_w(2, 95)]
    nxt, best, underway = recommend(windows, [], utc(2026, 9, 12, 3), PERTH, 60.0)
    assert (nxt, best, underway) == (None, None, None)


def test_carried_session_is_underway_and_next_does_not_overlap_it() -> None:
    windows = [_w(2, 80), _w(3, 82), _w(5, 70)]
    carried = windows[0]
    now = utc(2026, 9, 12, 3, 10)
    nxt, _, underway = recommend(windows, [], now, PERTH, 60.0, carried=carried)
    assert underway is not None and underway.window == carried
    # 03:00-06:00 overlaps the underway 02:00-05:00, so the next starts at 05:00.
    assert nxt is not None and nxt.window == windows[2]

    # Once it ends it is no longer underway; at 05:00 the 05:00 window has itself
    # started, so nothing upcoming is left in this payload.
    nxt, _, underway = recommend(windows, [], utc(2026, 9, 12, 5), PERTH, 60.0, carried=carried)
    assert underway is None
    assert nxt is None


def test_window_confidence_is_full_only_when_every_hour_is(mindarie) -> None:
    start = utc(2026, 9, 12, 0)
    hourly = _series([80.0] * 3, start) + _series([80.0], start + 3 * _H, Confidence.OUTLOOK)
    windows = sorted(best_windows(mindarie, hourly, CFG), key=lambda w: w.start_utc)
    assert [w.confidence for w in windows] == [Confidence.FULL, Confidence.OUTLOOK]


def test_next_view_change_is_next_window_boundary(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    bundle = _replay(
        mindarie, weather_payload, marine_fine_payload, marine_extended_payload, AT_10AM
    )
    now = AT_10AM + timedelta(minutes=17)
    nxt = next_view_change(bundle, now)
    assert nxt is not None
    assert nxt > now
    assert nxt - now <= _H  # windows start every hour while scored hours remain


@pytest.mark.parametrize("min_score", [60.0, 75.0])
def test_threshold_comes_from_config(
    min_score, mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    cfg = replace(REPLAY_CFG, next_session_min_score=min_score)
    bundle = build_forecast(
        mindarie,
        weather_payload,
        marine_fine_payload,
        marine_extended_payload,
        cfg,
        now_utc=AT_10AM,
    )
    view = view_at(bundle, AT_10AM)
    if view.next_session is not None:
        assert view.next_session.window.score >= min_score
