"""Release 3 of docs/improvement-plan.md: clear changes in conditions.

Each test edits the saved Mindarie capture for a few hours, replays it through the
production path (``core.build_forecast`` + ``view_at``) and checks that the change
in score / recommendation follows the documented rule in docs/scoring.md. The
default config (no profile) is used so the doc's tables apply unchanged.
"""

from __future__ import annotations

import copy
from datetime import datetime, timedelta
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from custom_components.fishing_forecast.const import default_scoring_config
from custom_components.fishing_forecast.core import build_forecast, view_at
from custom_components.fishing_forecast.models import (
    Component,
    Confidence,
    ForecastBundle,
    HourlyScore,
    LocationConfig,
    TideExtreme,
)
from tests.conftest import utc

CFG = default_scoring_config()
NOW = utc(2026, 9, 10, 2)  # 10:00 Perth, fixture capture morning
PERTH = ZoneInfo("Australia/Perth")
_H = timedelta(hours=1)


def _build(loc: LocationConfig, weather: dict, fine: dict | None, ext: dict | None):
    return build_forecast(loc, weather, fine, ext, CFG, days=14, now_utc=NOW)


def _local_key(t: datetime) -> str:
    return t.astimezone(PERTH).strftime("%Y-%m-%dT%H:00")


def _edit(payload: dict, times: list[datetime], **fields: Any) -> dict:
    """Copy of an Open-Meteo payload with ``fields`` overwritten at ``times``."""

    out = copy.deepcopy(payload)
    index = {t: i for i, t in enumerate(out["hourly"]["time"])}
    for t in times:
        i = index[_local_key(t)]
        for name, value in fields.items():
            out["hourly"][name][i] = value
    return out


def _by_time(bundle: ForecastBundle) -> dict[datetime, HourlyScore]:
    return {h.time_utc: h for h in bundle.hourly}


def _span(start: datetime, hours: int) -> list[datetime]:
    return [start + i * _H for i in range(hours)]


@pytest.fixture
def base(mindarie, weather_payload, marine_fine_payload, marine_extended_payload):
    return _build(mindarie, weather_payload, marine_fine_payload, marine_extended_payload)


def test_onshore_gale_moves_the_best_window(
    base, mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    # §3: 30 km/h dead onshore scores ~3.5 for wind. Put it over the current best
    # window (and an hour either side): the recommendation must move elsewhere.
    best = view_at(base, NOW).best_in_forecast
    assert best is not None
    hit = _span(best.window.start_utc - _H, 5)
    weather = _edit(
        weather_payload, hit, wind_speed_10m=30.0, wind_direction_10m=270.0, wind_gusts_10m=35.0
    )
    after = _build(mindarie, weather, marine_fine_payload, marine_extended_payload)
    hours = _by_time(after)
    for t in hit:
        assert hours[t].components.wind == pytest.approx(3.5, abs=0.01)
        assert hours[t].wind_class == "onshore"
    moved = view_at(after, NOW).best_in_forecast
    assert moved is not None
    assert moved.window.start_utc != best.window.start_utc
    assert moved.window.score <= best.window.score


def test_calm_raises_every_edited_hour(
    base, mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    # §3: at dead calm the wind score is the speed sub-score (100) whatever the
    # coastline; nothing else changes, so no edited hour can score lower.
    day = _span(utc(2026, 9, 12, 22), 12)  # 13 Sep 06:00-17:00 Perth
    weather = _edit(weather_payload, day, wind_speed_10m=0.0, wind_gusts_10m=0.0)
    after = _by_time(_build(mindarie, weather, marine_fine_payload, marine_extended_payload))
    before = _by_time(base)
    for t in day:
        assert after[t].components.wind == pytest.approx(100.0)
        assert after[t].score >= before[t].score
        assert after[t].components.swell == before[t].components.swell


def test_gusts_apply_the_documented_penalty(
    base, mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    # §3: gust >= 1.6 x speed and > 25 km/h multiplies the wind score by 0.85.
    before = _by_time(base)
    steady = [
        h.time_utc
        for h in base.hourly[:96]
        if h.weather.wind_speed_kmh >= 10
        and (h.weather.wind_gust_kmh or 0) < 1.6 * h.weather.wind_speed_kmh
    ][:6]
    assert steady
    weather = copy.deepcopy(weather_payload)
    index = {t: i for i, t in enumerate(weather["hourly"]["time"])}
    for t in steady:
        i = index[_local_key(t)]
        speed = weather["hourly"]["wind_speed_10m"][i]
        weather["hourly"]["wind_gusts_10m"][i] = max(26.0, 1.6 * speed + 1)
    after = _by_time(_build(mindarie, weather, marine_fine_payload, marine_extended_payload))
    for t in steady:
        assert after[t].components.wind == pytest.approx(before[t].components.wind * 0.85)


def test_long_period_swell_counts_as_bigger(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    # §4.2: at the same 1.8 m, 16 s is treated as ~2.3 m (past the favourable band)
    # and 6 s as ~1.4 m (inside it), so swell score orders 6 s >= 10 s > 16 s.
    hours = _span(utc(2026, 9, 11, 0), 6)

    def swell_at(period: float) -> list[float]:
        fine = _edit(marine_fine_payload, hours, swell_wave_height=1.8, swell_wave_period=period)
        bundle = _build(mindarie, weather_payload, fine, marine_extended_payload)
        by = _by_time(bundle)
        return [by[t].components.swell for t in hours]

    short, neutral, long_ = swell_at(6.0), swell_at(10.0), swell_at(16.0)
    for s, n, lg in zip(short, neutral, long_, strict=True):
        assert s >= n > lg


def test_changing_tide_follows_the_documented_curve(base):
    # §5: the run from 2 h before to 1 h after high scores >= 85; within 30 min of
    # low (and not in that run) scores the at-low 50.
    near_high = near_low = 0
    for h in base.hourly:
        if h.tide is None or h.components.tide is None or h.confidence is not Confidence.FULL:
            continue
        nxt, last = h.tide.next_extreme, h.tide.last_extreme
        if (
            nxt is not None
            and nxt.kind is TideExtreme.HIGH
            and h.tide.minutes_to_next_extreme <= 120
        ):
            assert h.components.tide >= 90
            near_high += 1
        elif (
            last is not None
            and last.kind is TideExtreme.HIGH
            and h.tide.minutes_since_last_extreme <= 60
        ):
            assert h.components.tide >= 85
            near_high += 1
        elif (
            nxt is not None and nxt.kind is TideExtreme.LOW and h.tide.minutes_to_next_extreme <= 30
        ) or (
            last is not None
            and last.kind is TideExtreme.LOW
            and h.tide.minutes_since_last_extreme <= 30
        ):
            assert h.components.tide == 50
            near_low += 1
    assert near_high > 10 and near_low > 0


def test_marine_outage_mid_forecast_prefers_full_windows(
    base, mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    # §1/§15: losing fine marine (swell + modelled tide) from 12 Sep onward turns
    # those hours Outlook (swell and tide drop out of the weights); "Best in
    # forecast" then comes from the windows that still have full coverage.
    cut = utc(2026, 9, 11, 16)  # 12 Sep 00:00 Perth
    lost = [t for t in (h.time_utc for h in base.hourly) if t >= cut]
    nulls = {f: None for f in marine_fine_payload["hourly"] if f != "time"}
    fine = _edit(
        marine_fine_payload,
        [t for t in lost if _local_key(t) in marine_fine_payload["hourly"]["time"]],
        **nulls,
    )
    after = _build(mindarie, weather_payload, fine, marine_extended_payload)
    for h in after.hourly:
        if h.time_utc >= cut:
            assert h.confidence is Confidence.OUTLOOK
            assert Component.SWELL not in h.weights_used
            assert Component.TIDE not in h.weights_used
    view = view_at(after, NOW)
    full = [w for w in after.windows if w.start_utc > NOW and w.confidence is Confidence.FULL]
    assert full
    assert view.best_in_forecast is not None
    assert view.best_in_forecast.window.confidence is Confidence.FULL
    assert view.best_in_forecast.window.start_utc < cut
    assert view.best_in_forecast.window.score == max(w.score for w in full)
