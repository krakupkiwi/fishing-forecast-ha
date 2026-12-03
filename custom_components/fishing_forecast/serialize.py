"""Plain-dict serialisers for the core dataclasses (websocket + diagnostics).

Every value here is JSON-native: ISO strings, numbers, bools, None, str enums.
``None`` always means "not available from the feed"; a real zero stays ``0``.
"""

from __future__ import annotations

from datetime import timedelta
from typing import Any

from .models import (
    AstroDay,
    ComponentScores,
    DailyForecast,
    FishingWindow,
    ForecastBundle,
    ForecastView,
    HourlyScore,
    Recommendation,
    SolunarPeriod,
    TideExtreme,
    TideExtremePoint,
    TideSourceInfo,
    rating_for,
)
from .util import hhmm_local, local_date_of

NO_NEXT_SESSION_MESSAGE = "No upcoming window rated Fair or better"


def _round(value: float | None, digits: int = 1) -> float | None:
    return round(value, digits) if value is not None else None


def _iso(value: Any) -> str | None:
    return value.isoformat() if value is not None else None


def window_to_dict(window: FishingWindow | None, tz: str | None = None) -> dict[str, Any] | None:
    """UTC ``start``/``end`` always; with ``tz`` also the fishing location's local
    start date and clock times, and whether the session ends on the next day."""

    if window is None:
        return None
    out: dict[str, Any] = {
        "start": window.start_utc.isoformat(),
        "end": window.end_utc.isoformat(),
        "end_is_inclusive_sample": window.is_end_inclusive_sample,
        "score": round(window.score, 1),
        "rating": rating_for(window.score).value,
        "confidence": window.confidence.value,
        "coverage_notes": list(window.coverage_notes),
    }
    if tz is not None:
        start_day = local_date_of(window.start_utc, tz)
        # ``end`` is exclusive: a session ending exactly at local midnight
        # finishes on its start day.
        end_day = local_date_of(window.end_utc - timedelta(microseconds=1), tz)
        out["date"] = start_day.isoformat()
        out["start_local"] = hhmm_local(window.start_utc, tz)
        out["end_local"] = hhmm_local(window.end_utc, tz)
        out["ends_next_day"] = end_day > start_day
    return out


def recommendation_to_dict(rec: Recommendation | None, tz: str) -> dict[str, Any] | None:
    if rec is None:
        return None
    out = window_to_dict(rec.window, tz) or {}
    out["rating"] = rec.rating.value
    out["highlights"] = list(rec.highlights)
    return out


def _components_to_dict(components: ComponentScores) -> dict[str, float | None]:
    return {
        comp: (round(value, 1) if value is not None else None)
        for comp, value in (
            ("wind", components.wind),
            ("swell", components.swell),
            ("tide", components.tide),
            ("solunar", components.solunar),
            ("sun", components.sun),
            ("rain", components.rain),
            ("pressure", components.pressure),
        )
    }


def hour_to_dict(hour: HourlyScore) -> dict[str, Any]:
    weather = hour.weather
    marine = hour.marine
    tide = hour.tide
    return {
        "time": hour.time_utc.isoformat(),
        "score": _round(hour.score),
        "rating": hour.rating.value,
        "confidence": hour.confidence.value,
        "components": _components_to_dict(hour.components),
        "weights": {c.value: round(w, 3) for c, w in hour.weights_used.items()},
        "wind_class": hour.wind_class.value if hour.wind_class else None,
        "pressure_trend": hour.pressure_trend.value if hour.pressure_trend else None,
        "inside_major": hour.inside_major,
        "inside_minor": hour.inside_minor,
        # raw conditions for the day-detail view
        "wind_speed_kmh": _round(weather.wind_speed_kmh) if weather else None,
        "wind_direction_deg": _round(weather.wind_direction_deg, 0) if weather else None,
        "wind_gust_kmh": _round(weather.wind_gust_kmh) if weather else None,
        "precip_mm_h": _round(weather.precip_mm_h, 2) if weather else None,
        "pressure_hpa": _round(weather.pressure_msl_hpa) if weather else None,
        "air_temp_c": _round(weather.air_temp_c) if weather else None,
        "cloud_cover_pct": _round(weather.cloud_cover_pct, 0) if weather else None,
        "humidity_pct": _round(weather.humidity_pct, 0) if weather else None,
        "visibility_m": _round(weather.visibility_m, 0) if weather else None,
        "uv_index": _round(weather.uv_index) if weather else None,
        "swell_height_m": _round(marine.swell_height_m, 2) if marine else None,
        "swell_period_s": _round(marine.swell_period_s) if marine else None,
        "swell_direction_deg": _round(marine.swell_direction_deg, 0) if marine else None,
        "wave_height_m": _round(marine.wave_height_m, 2) if marine else None,
        "sst_c": _round(marine.sst_c) if marine else None,
        "current_kmh": _round(marine.current_kmh) if marine else None,
        "current_direction_deg": _round(marine.current_direction_deg, 0) if marine else None,
        "tide_height_m": _round(tide.height_m, 2) if tide else None,
        "tide_state": tide.direction.value if tide and tide.direction else None,
        # input provenance (docs/improvement-plan.md §2)
        "marine_source": hour.marine_source,
        "tide_source": hour.tide_source,
        "tide_station": hour.tide_station,
    }


def _tide_range(extremes: list[TideExtremePoint]) -> float | None:
    """Highest high minus lowest low among the day's turning points."""

    highs = [e.height_m for e in extremes if e.kind is TideExtreme.HIGH]
    lows = [e.height_m for e in extremes if e.kind is TideExtreme.LOW]
    if not highs or not lows:
        return None
    return round(max(highs) - min(lows), 2)


def _astro_to_dict(astro: AstroDay | None, tz: str) -> dict[str, Any]:
    def t(value: Any) -> str | None:
        return hhmm_local(value, tz) if value is not None else None

    if astro is None:
        return {
            "nautical_dawn": None,
            "nautical_dusk": None,
            "moonrise": None,
            "moonset": None,
            "moon_phase": None,
            "moon_illumination": None,
        }
    return {
        "nautical_dawn": t(astro.nautical_dawn_utc),
        "nautical_dusk": t(astro.nautical_dusk_utc),
        "moonrise": t(astro.moonrise_utc),
        "moonset": t(astro.moonset_utc),
        "moon_phase": _round(astro.moon_phase_fraction, 3),
        "moon_illumination": _round(astro.moon_illumination, 3),
    }


def day_to_dict(
    day: DailyForecast,
    tz: str | None = None,
    astro: AstroDay | None = None,
    extremes: list[TideExtremePoint] | None = None,
) -> dict[str, Any]:
    out = {
        "date": day.date_local.isoformat(),
        "score": (round(day.score, 1) if day.score is not None else None),
        "rating": day.rating.value,
        "confidence": day.confidence.value,
        "best_window": window_to_dict(day.best_window, tz),
        "second_window": window_to_dict(day.second_window, tz),
        "sunrise": day.sunrise_local,
        "sunset": day.sunset_local,
        "highlights": list(day.highlights),
        "no_remaining_window": day.no_remaining_window,
    }
    if tz is not None:
        out.update(_astro_to_dict(astro, tz))
        out["tide_range_m"] = _tide_range(extremes or [])
    return out


def _days(bundle: ForecastBundle, daily: tuple[DailyForecast, ...]) -> list[dict[str, Any]]:
    tz = bundle.location.timezone
    by_day: dict[Any, list[TideExtremePoint]] = {}
    for e in bundle.tide_extremes:
        by_day.setdefault(local_date_of(e.time_utc, tz), []).append(e)
    return [
        day_to_dict(d, tz, bundle.astro_by_date.get(d.date_local), by_day.get(d.date_local))
        for d in daily
    ]


def tide_info_to_dict(info: TideSourceInfo) -> dict[str, Any]:
    return {
        "modelled_hours": info.modelled_hours,
        "harmonic_hours": info.harmonic_hours,
        "station": info.station_name,
        "station_key": info.station_key,
        "datum": info.datum,
    }


def health_to_dict(bundle: ForecastBundle) -> dict[str, str]:
    return {
        "weather": bundle.health.weather.value,
        "marine_fine": bundle.health.marine_fine.value,
        "marine_extended": bundle.health.marine_extended.value,
        "astronomy": bundle.health.astronomy.value,
    }


def view_to_dict(view: ForecastView) -> dict[str, Any]:
    """The time-dependent part the card and sensors share: both recommendations,
    any underway session, and the remaining-window daily rows."""

    tz = view.bundle.location.timezone
    return {
        "generated": _iso(view.bundle.generated_utc),
        "as_of": view.now_utc.isoformat(),
        "timezone": tz,
        "location": view.bundle.location.name,
        "next_session": recommendation_to_dict(view.next_session, tz),
        "next_session_message": None if view.next_session else NO_NEXT_SESSION_MESSAGE,
        "best_in_forecast": recommendation_to_dict(view.best_in_forecast, tz),
        "underway": recommendation_to_dict(view.underway, tz),
        "next_high_tide": tide_extreme_to_dict(view.next_high_tide)
        if view.next_high_tide
        else None,
        "next_low_tide": tide_extreme_to_dict(view.next_low_tide) if view.next_low_tide else None,
        "tide": tide_info_to_dict(view.bundle.tide_info),
        "days": _days(view.bundle, view.daily),
    }


def bundle_summary(bundle: ForecastBundle) -> dict[str, Any]:
    """Compact view for entity attributes: daily rows only, no hourly."""

    best = bundle.best_day
    tz = bundle.location.timezone
    return {
        "generated": _iso(bundle.generated_utc),
        "timezone": tz,
        "location": bundle.location.name,
        "best_day": best.date_local.isoformat() if best else None,
        "best_score": (round(best.score, 1) if best and best.score is not None else None),
        "best_rating": best.rating.value if best else None,
        "best_window": window_to_dict(best.best_window, tz) if best else None,
        "health": health_to_dict(bundle),
        "tide": tide_info_to_dict(bundle.tide_info),
        "days": _days(bundle, bundle.daily),
    }


def period_to_dict(period: SolunarPeriod) -> dict[str, Any]:
    return {
        "kind": period.kind.value,
        "start": period.start_utc.isoformat(),
        "end": period.end_utc.isoformat(),
        "centre": period.centre_utc.isoformat(),
        "event": period.centre_event,
    }


def tide_extreme_to_dict(point: TideExtremePoint) -> dict[str, Any]:
    return {
        "time": point.time_utc.isoformat(),
        "kind": point.kind.value,
        "height_m": round(point.height_m, 2),
    }


def bundle_full(bundle: ForecastBundle) -> dict[str, Any]:
    """Everything, for the websocket command and diagnostics."""

    return {
        **bundle_summary(bundle),
        "hourly": [hour_to_dict(h) for h in bundle.hourly],
        "solunar_periods": [period_to_dict(p) for p in bundle.solunar_periods],
        "tide_extremes": [tide_extreme_to_dict(e) for e in bundle.tide_extremes],
    }
