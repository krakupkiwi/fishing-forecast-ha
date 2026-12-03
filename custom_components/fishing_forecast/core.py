"""End-to-end forecast build: Open-Meteo payloads -> ForecastBundle.

Pure and synchronous. The Home Assistant coordinator does the HTTP I/O and runs
the ``ephem`` astronomy step in the executor, then calls :func:`build_forecast`
with the raw JSON. Nothing here imports Home Assistant.
"""

from __future__ import annotations

from dataclasses import replace
from datetime import UTC, date, datetime, timedelta
import logging
from typing import Any

from .api._common import OpenMeteoError
from .api.open_meteo_marine import parse_marine
from .api.open_meteo_weather import parse_weather
from .astronomy import ephemeris, solunar
from .models import (
    AstroDay,
    DataHealth,
    FishingWindow,
    ForecastBundle,
    ForecastView,
    HourlyScore,
    LocationConfig,
    MarineHour,
    ScoringConfig,
    SourceHealth,
    TideExtreme,
    TideSample,
    TideSourceInfo,
)
from .scoring import engine
from .scoring import tide as tide_mod
from .scoring import windows as windows_mod
from .tide_harmonic import TideStation, extend_tide_samples, resolve_station
from .util import local_date_of, local_midnight_utc

_LOGGER = logging.getLogger(__name__)

_ASTRO_PAD_DAYS = 2


def _compute_astro(
    location: LocationConfig, first_local_day: date, days: int
) -> tuple[list[AstroDay], SourceHealth]:
    try:
        astro = ephemeris.compute(location, first_local_day, days + _ASTRO_PAD_DAYS)
        return astro, SourceHealth.OK
    except Exception:
        _LOGGER.exception("astronomy computation failed; continuing without solunar/sun")
        return [], SourceHealth.FAILED


def _marine_source(marine: MarineHour | None) -> str | None:
    if marine is None:
        return None
    if marine.has_fine_marine:
        return "fine"
    if any(
        v is not None for v in (marine.swell_height_m, marine.wave_height_m, marine.swell_period_s)
    ):
        return "coarse"
    return None


def _with_provenance(
    hour: HourlyScore,
    modelled_tide: bool,
    station: TideStation | None,
) -> HourlyScore:
    if modelled_tide:
        tide_source: str | None = "modelled"
    elif hour.tide is not None and hour.tide.height_m is not None and station is not None:
        tide_source = "harmonic"
    else:
        tide_source = None
    return replace(
        hour,
        marine_source=_marine_source(hour.marine),
        tide_source=tide_source,
        tide_station=station.name if tide_source == "harmonic" and station else None,
    )


def _tide_info(hourly: list[HourlyScore], station: TideStation | None) -> TideSourceInfo:
    modelled = sum(1 for h in hourly if h.tide_source == "modelled")
    harmonic = sum(1 for h in hourly if h.tide_source == "harmonic")
    if modelled:
        datum = "Open-Meteo modelled sea level, metres relative to mean sea level"
        if harmonic and station is not None:
            datum += (
                f"; past its horizon, the {station.name} harmonic prediction is offset "
                "to continue the modelled series"
            )
    elif harmonic and station is not None:
        datum = (
            f"{station.name} harmonic prediction (astronomical tide only), metres on the "
            f"tide-gauge datum it was fitted to (mean level {station.mean_m:.2f} m)"
        )
    else:
        datum = None
    return TideSourceInfo(
        modelled_hours=modelled,
        harmonic_hours=harmonic,
        station_key=station.key if station and harmonic else None,
        station_name=station.name if station and harmonic else None,
        datum=datum,
    )


def build_forecast(
    location: LocationConfig,
    weather_payload: dict[str, Any],
    marine_fine_payload: dict[str, Any] | None,
    marine_extended_payload: dict[str, Any] | None,
    cfg: ScoringConfig,
    *,
    days: int = 14,
    now_utc: datetime | None = None,
) -> ForecastBundle:
    now = now_utc or datetime.now(UTC)
    tz = location.timezone

    weather_hours = parse_weather(weather_payload)
    if not weather_hours:
        raise OpenMeteoError("weather payload contained no hourly data")

    marine_health_fine = SourceHealth.OK
    marine_health_ext = SourceHealth.OK
    try:
        marine_hours = parse_marine(marine_fine_payload, marine_extended_payload)
    except OpenMeteoError:
        _LOGGER.warning("marine payload error; producing a weather/solunar outlook only")
        marine_hours = []
        marine_health_fine = marine_health_ext = SourceHealth.FAILED
    if marine_fine_payload is None or not any(m.has_fine_marine for m in marine_hours):
        marine_health_fine = SourceHealth.FAILED
    if marine_extended_payload is None:
        marine_health_ext = SourceHealth.FAILED

    first_day = local_date_of(weather_hours[0].time_utc, tz)
    astro, astro_health = _compute_astro(location, first_day, days)
    astro_by_date = {a.date_local: a for a in astro}
    periods = solunar.periods(astro, cfg)

    marine_by_time = {m.time_utc: m for m in marine_hours}

    # Modelled tide where Open-Meteo has it; harmonic prediction past its horizon
    # so tide scoring covers the whole forecast, not just the first ~9.5 days.
    sea_by_time = {m.time_utc: m.sea_level_m for m in marine_hours}
    station = resolve_station(location.tide_station, location.latitude, location.longitude)
    tide_samples = extend_tide_samples(
        [TideSample(w.time_utc, sea_by_time.get(w.time_utc)) for w in weather_hours],
        station,
    )
    tide_states = tide_mod.derive(tide_samples, cfg)
    tide_by_time = {t.time_utc: t for t in tide_states}
    all_extremes = tide_mod.find_extrema(tide_samples, cfg)

    hourly = engine.score_series(
        location, weather_hours, marine_by_time, tide_by_time, periods, astro_by_date, cfg
    )

    cutoff = first_day + timedelta(days=days)
    hourly = [
        _with_provenance(h, sea_by_time.get(h.time_utc) is not None, station)
        for h in hourly
        if local_date_of(h.time_utc, tz) < cutoff
    ]
    solunar_periods = tuple(p for p in periods if local_date_of(p.centre_utc, tz) < cutoff)
    tide_extremes = tuple(e for e in all_extremes if local_date_of(e.time_utc, tz) < cutoff)

    windows = windows_mod.best_windows(location, hourly, cfg)
    # Rows as of the generation time: windows that already started are excluded.
    daily = windows_mod.summarise_days(location, hourly, windows, astro_by_date, cfg, now_utc=now)

    scored_days = [d for d in daily if d.score is not None]
    best_day = max(scored_days, key=lambda d: d.score or 0.0) if scored_days else None

    health = DataHealth(
        weather=SourceHealth.OK,
        marine_fine=marine_health_fine,
        marine_extended=marine_health_ext,
        astronomy=astro_health,
        generated_utc=now,
    )

    return ForecastBundle(
        location=location,
        generated_utc=now,
        hourly=tuple(hourly),
        daily=tuple(daily),
        best_day=best_day,
        health=health,
        solunar_periods=solunar_periods,
        tide_extremes=tide_extremes,
        windows=tuple(windows),
        tide_info=_tide_info(hourly, station),
        scoring=cfg,
        astro_by_date=astro_by_date,
    )


def view_at(
    bundle: ForecastBundle,
    now_utc: datetime,
    carried: FishingWindow | None = None,
) -> ForecastView:
    """The forecast as it should be shown at ``now_utc``.

    Pure: recomputed from the bundle's stored windows, so the Home Assistant
    side can call it between source refreshes (when a window starts or ends)
    without re-fetching. A window that cannot be recommended from this payload
    (it has started, or the payload has run out) simply drops out. ``carried``
    is the previously recommended next session, shown as underway while it runs.
    """

    cfg = bundle.scoring
    tz = bundle.location.timezone
    min_score = cfg.next_session_min_score if cfg is not None else 60.0
    next_session, best, underway = windows_mod.recommend(
        bundle.windows, bundle.hourly, now_utc, tz, min_score, carried
    )
    if cfg is not None:
        daily = tuple(
            windows_mod.summarise_days(
                bundle.location,
                bundle.hourly,
                bundle.windows,
                bundle.astro_by_date,
                cfg,
                now_utc=now_utc,
            )
        )
    else:
        daily = bundle.daily
    upcoming_tides = [e for e in bundle.tide_extremes if e.time_utc > now_utc]
    return ForecastView(
        bundle=bundle,
        now_utc=now_utc,
        daily=daily,
        next_session=next_session,
        best_in_forecast=best,
        underway=underway,
        next_high_tide=next((e for e in upcoming_tides if e.kind is TideExtreme.HIGH), None),
        next_low_tide=next((e for e in upcoming_tides if e.kind is TideExtreme.LOW), None),
    )


def next_view_change(bundle: ForecastBundle, now_utc: datetime) -> datetime | None:
    """The next instant :func:`view_at` can give a different answer: a window
    start or end (one starts being underway / stops being upcoming), a tide turn
    (next high/low moves on) or the next local midnight (the "today" row moves on)."""

    tz = bundle.location.timezone
    candidates = [t for w in bundle.windows for t in (w.start_utc, w.end_utc) if t > now_utc]
    candidates += [e.time_utc for e in bundle.tide_extremes if e.time_utc > now_utc]
    candidates.append(local_midnight_utc(local_date_of(now_utc, tz) + timedelta(days=1), tz))
    return min(candidates)
