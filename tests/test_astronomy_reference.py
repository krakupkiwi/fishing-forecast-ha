"""Release 3 of docs/improvement-plan.md: sun, moon and solunar checks.

Reference: Open-Meteo's own daily sunrise/sunset/moonrise/moonset/moon phase in
the saved Mindarie capture (an independent algorithm from ephem), for the same
coordinates and dates. Offline and reproducible. Results are tabulated in
docs/validation.md; the tolerances here are a little wider than the worst error
seen there so a library update does not flake, but far tighter than the older
broad checks in test_ephemeris.py.
"""

from __future__ import annotations

from datetime import date, timedelta
from zoneinfo import ZoneInfo

from custom_components.fishing_forecast.api.open_meteo_weather import parse_daily_astro
from custom_components.fishing_forecast.astronomy import ephemeris, solunar
from custom_components.fishing_forecast.const import default_scoring_config
from custom_components.fishing_forecast.models import SolunarKind

PERTH = ZoneInfo("Australia/Perth")


def _pairs(mindarie, weather_payload):
    ref = parse_daily_astro(weather_payload)
    ours = {a.date_local: a for a in ephemeris.compute(mindarie, ref[0].date_local, len(ref))}
    return [(r, ours[r.date_local]) for r in ref]


def test_sun_events_within_two_minutes(mindarie, weather_payload):
    pairs = _pairs(mindarie, weather_payload)
    assert len(pairs) == 16
    for ref, got in pairs:
        assert abs(got.sunrise_utc - ref.sunrise_utc) <= timedelta(minutes=2)
        assert abs(got.sunset_utc - ref.sunset_utc) <= timedelta(minutes=2)


def test_moon_events_within_three_minutes_and_agree_on_missing(mindarie, weather_payload):
    compared = 0
    for ref, got in _pairs(mindarie, weather_payload):
        for mine, theirs in (
            (got.moonrise_utc, ref.moonrise_utc),
            (got.moonset_utc, ref.moonset_utc),
        ):
            # A day with no moonrise/moonset must be missing in both sources.
            assert (mine is None) == (theirs is None), ref.date_local
            if mine is not None and theirs is not None:
                assert abs(mine - theirs) <= timedelta(minutes=3), ref.date_local
                compared += 1
    assert compared == 31  # 16 rises + 15 sets (no moonset on 17 Sep local)


def test_moon_phase_within_three_hundredths(mindarie, weather_payload):
    for ref, got in _pairs(mindarie, weather_payload):
        diff = abs(got.moon_phase_fraction - ref.moon_phase_fraction)
        assert min(diff, 1.0 - diff) <= 0.03, ref.date_local


def test_solunar_periods_match_their_documented_centres_and_widths(mindarie):
    # docs/scoring.md §6: majors centred on upper/lower transit (120 min), minors
    # on moonrise/moonset (60 min).
    cfg = default_scoring_config()
    days = ephemeris.compute(mindarie, date(2026, 9, 10), 14)
    periods = solunar.periods(days, cfg)
    events = {
        "moon_upper_transit": [d.moon_upper_transit_utc for d in days],
        "moon_lower_transit": [d.moon_lower_transit_utc for d in days],
        "moonrise": [d.moonrise_utc for d in days],
        "moonset": [d.moonset_utc for d in days],
    }
    for p in periods:
        assert p.centre_utc in events[p.centre_event]
        width = p.end_utc - p.start_utc
        if p.kind is SolunarKind.MAJOR:
            assert p.centre_event.endswith("transit") and width == timedelta(minutes=120)
        else:
            assert p.centre_event in ("moonrise", "moonset") and width == timedelta(minutes=60)
        assert p.start_utc + width / 2 == p.centre_utc
    # every event appears exactly once (dedupe must not drop distinct events)
    for label, centres in events.items():
        got = sorted(p.centre_utc for p in periods if p.centre_event == label)
        assert got == sorted(c for c in centres if c is not None)


def test_solunar_periods_cross_local_midnight_intact(mindarie):
    cfg = default_scoring_config()
    days = ephemeris.compute(mindarie, date(2026, 9, 10), 30)
    crossing = [
        p
        for p in solunar.periods(days, cfg)
        if p.start_utc.astimezone(PERTH).date() != p.end_utc.astimezone(PERTH).date()
    ]
    assert crossing, "expected at least one period spanning local midnight in 30 days"
    for p in crossing:
        start, end = p.start_utc.astimezone(PERTH), p.end_utc.astimezone(PERTH)
        assert end.date() == start.date() + timedelta(days=1)
        assert p.end_utc - p.start_utc in (timedelta(minutes=60), timedelta(minutes=120))
