"""Release 2 of docs/improvement-plan.md: window-level coverage and input provenance."""

from __future__ import annotations

from datetime import timedelta
import json

from custom_components.fishing_forecast.core import build_forecast, view_at
from custom_components.fishing_forecast.models import Component, Confidence
from custom_components.fishing_forecast.profiles import scoring_config_for
from custom_components.fishing_forecast.serialize import bundle_full, view_to_dict
from custom_components.fishing_forecast.util import local_date_of
from tests.conftest import utc

CFG = scoring_config_for("beach_sport")
NOW = utc(2026, 9, 10, 2)  # 10:00 Perth, fixture capture morning
_H = timedelta(hours=1)


def _bundle(mindarie, weather, fine, ext, cfg=CFG):
    return build_forecast(mindarie, weather, fine, ext, cfg, days=14, now_utc=NOW)


def test_hourly_provenance_tracks_each_source(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    bundle = _bundle(mindarie, weather_payload, marine_fine_payload, marine_extended_payload)
    marine = [h.marine_source for h in bundle.hourly]
    tide = [h.tide_source for h in bundle.hourly]
    # fine first, then the coarse 16-day model; never back again
    assert marine[0] == "fine"
    assert marine[-1] == "coarse"
    first_coarse = marine.index("coarse")
    assert all(m == "fine" for m in marine[:first_coarse])
    assert all(m == "coarse" for m in marine[first_coarse:])
    # modelled tide first, then the Fremantle harmonic fallback
    assert tide[0] == "modelled"
    assert tide[-1] == "harmonic"
    assert {h.tide_station for h in bundle.hourly if h.tide_source == "harmonic"} == {"Fremantle"}
    # FULL exactly where both fine marine and modelled tide are present
    for h in bundle.hourly:
        full = h.marine_source == "fine" and h.tide_source == "modelled"
        assert (h.confidence is Confidence.FULL) == full


def test_window_spanning_marine_cutoff_is_outlook(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    # Plan acceptance check: a window that spans the marine coverage cutoff
    # shows Outlook, even if most of the day has full data.
    bundle = _bundle(mindarie, weather_payload, marine_fine_payload, marine_extended_payload)
    by_time = {h.time_utc: h for h in bundle.hourly}
    spanning = [
        w
        for w in bundle.windows
        if by_time[w.start_utc].marine_source == "fine"
        and by_time[w.end_utc - _H].marine_source != "fine"
    ]
    assert spanning
    for w in spanning:
        assert w.confidence is Confidence.OUTLOOK
        assert "Fine swell forecast ends during this session" in w.coverage_notes

    later = [w for w in bundle.windows if by_time[w.start_utc].marine_source == "coarse"]
    assert later
    assert all("Fine swell forecast ends before this session" in w.coverage_notes for w in later)

    harmonic = [w for w in bundle.windows if by_time[w.start_utc].tide_source == "harmonic"]
    assert harmonic
    assert all("Tide estimated from Fremantle" in w.coverage_notes for w in harmonic)

    full = [w for w in bundle.windows if w.confidence is Confidence.FULL]
    assert full
    assert all(w.coverage_notes == () for w in full)


def test_marine_outage_still_recommends_and_explains(mindarie, weather_payload):
    # Plan acceptance check: during a marine outage the card can explain which
    # inputs are missing, and recommendations are made from the remaining data.
    bundle = _bundle(mindarie, weather_payload, None, None)
    view = view_at(bundle, NOW)
    assert view.best_in_forecast is not None
    notes = view.best_in_forecast.window.coverage_notes
    assert "No swell forecast for this session" in notes
    assert "Tide estimated from Fremantle" in notes
    out = view_to_dict(view)
    assert out["best_in_forecast"]["coverage_notes"] == list(notes)
    assert out["best_in_forecast"]["confidence"] == "outlook"


def test_why_this_window_only_cites_weighted_inputs(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    # Plan acceptance check: a tide or swell condition appears under "Why this
    # window" only when it contributed to the score.
    bundle = _bundle(mindarie, weather_payload, marine_fine_payload, marine_extended_payload)
    view = view_at(bundle, NOW)
    by_time = {h.time_utc: h for h in bundle.hourly}
    for day in view.daily:
        w = day.best_window
        if w is None:
            continue
        hours = [by_time[w.start_utc + i * _H] for i in range(3)]
        tide_weighted = any(h.weights_used.get(Component.TIDE, 0) > 0 for h in hours)
        swell_weighted = any(h.weights_used.get(Component.SWELL, 0) > 0 for h in hours)
        if "Strong tide through the window" in day.highlights:
            assert tide_weighted
        if "Clean swell" in day.highlights:
            assert swell_weighted

    # Outlook hours compute a fallback tide score but never weight it.
    outlook = [h for h in bundle.hourly if h.confidence is Confidence.OUTLOOK]
    assert any(h.components.tide is not None for h in outlook)
    assert all(Component.TIDE not in h.weights_used for h in outlook)


def test_tide_info_states_source_and_datum(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    bundle = _bundle(mindarie, weather_payload, marine_fine_payload, marine_extended_payload)
    info = bundle.tide_info
    assert info.modelled_hours > 0 and info.harmonic_hours > 0
    assert info.station_name == "Fremantle"
    assert info.datum and "mean sea level" in info.datum

    harmonic_only = _bundle(mindarie, weather_payload, None, None).tide_info
    assert harmonic_only.modelled_hours == 0
    assert harmonic_only.datum and "gauge datum" in harmonic_only.datum


def test_view_has_next_high_and_low_tide(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    bundle = _bundle(mindarie, weather_payload, marine_fine_payload, marine_extended_payload)
    view = view_at(bundle, NOW)
    assert view.next_high_tide is not None and view.next_low_tide is not None
    assert view.next_high_tide.time_utc > NOW and view.next_low_tide.time_utc > NOW
    for point in (view.next_high_tide, view.next_low_tide):
        earlier = [
            e
            for e in bundle.tide_extremes
            if e.kind is point.kind and NOW < e.time_utc < point.time_utc
        ]
        assert earlier == []


def test_days_carry_sun_moon_and_tide_range(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    bundle = _bundle(mindarie, weather_payload, marine_fine_payload, marine_extended_payload)
    out = view_to_dict(view_at(bundle, NOW))
    json.dumps(out)
    day = out["days"][0]
    for key in ("sunrise", "sunset", "nautical_dawn", "nautical_dusk", "moon_phase"):
        assert day[key] is not None, key
    assert 0.0 <= day["moon_illumination"] <= 1.0
    # nautical dawn precedes sunrise, nautical dusk follows sunset (HH:MM strings)
    assert day["nautical_dawn"] < day["sunrise"]
    assert day["nautical_dusk"] > day["sunset"]
    assert day["tide_range_m"] is not None and day["tide_range_m"] > 0
    assert out["tide"]["station"] == "Fremantle"
    assert out["next_high_tide"]["kind"] == "high"


def test_hourly_payload_marks_missing_and_keeps_zero(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    full = bundle_full(
        _bundle(mindarie, weather_payload, marine_fine_payload, marine_extended_payload)
    )
    hours = full["hourly"]
    keys = {
        "air_temp_c",
        "cloud_cover_pct",
        "humidity_pct",
        "visibility_m",
        "uv_index",
        "sst_c",
        "current_kmh",
        "current_direction_deg",
        "marine_source",
        "tide_source",
    }
    assert keys <= set(hours[0])
    # Not requested when the fixtures were captured -> explicitly unavailable.
    assert all(h["humidity_pct"] is None for h in hours)
    # Fine marine supplies currents + SST; the coarse model does not.
    assert hours[0]["current_kmh"] is not None and hours[0]["sst_c"] is not None
    assert hours[-1]["current_kmh"] is None and hours[-1]["sst_c"] is None
    # A true zero is preserved, not dropped as "missing".
    assert any(h["precip_mm_h"] == 0 for h in hours)
    assert full["tide"]["datum"]


def test_estuary_profile_also_gets_window_coverage(
    mindarie, weather_payload, marine_fine_payload, marine_extended_payload
):
    cfg = scoring_config_for("estuary_marina")
    bundle = _bundle(mindarie, weather_payload, marine_fine_payload, marine_extended_payload, cfg)
    view = view_at(bundle, NOW)
    assert view.best_in_forecast is not None
    days = {local_date_of(w.start_utc, "Australia/Perth") for w in bundle.windows}
    assert len(days) == 14
