"""Rolling best-window selection + daily aggregation. See docs/scoring.md §11-§13.

The daily score is the best window's score, not the 24-hour mean, so a day with
one great session surrounded by junk is not punished.

Time rules (docs/improvement-plan.md §1): a window that has already started is
never a *new* recommendation, windows are grouped under the local date they
start on (so an overnight 23:00-02:00 session belongs to the evening it starts),
and preferred hours may wrap past midnight.
"""

from __future__ import annotations

from collections.abc import Iterable, Mapping, Sequence
from datetime import date, datetime, timedelta

from ..models import (
    AstroDay,
    Component,
    Confidence,
    DailyForecast,
    FishingWindow,
    HourlyScore,
    LocationConfig,
    Recommendation,
    ScoringConfig,
    rating_for,
)
from ..util import hhmm_local, local_date_of, local_hour_of

_HOUR = timedelta(hours=1)
_CENTRE_BOOST = 0.3


def triangular_weights(n: int, boost: float = _CENTRE_BOOST) -> list[float]:
    if n <= 1:
        return [1.0] * max(n, 0)
    mid = (n - 1) / 2
    return [1.0 + boost * (1.0 - abs(i - mid) / mid) for i in range(n)]


def _runs(hourly: Sequence[HourlyScore]) -> list[list[HourlyScore]]:
    """Maximal runs of consecutive (1 h apart) hours with a non-None score."""

    runs: list[list[HourlyScore]] = []
    current: list[HourlyScore] = []
    for h in hourly:
        if h.score is None:
            if current:
                runs.append(current)
                current = []
            continue
        if current and h.time_utc - current[-1].time_utc != _HOUR:
            runs.append(current)
            current = []
        current.append(h)
    if current:
        runs.append(current)
    return runs


def in_preferred_hours(local_hour: int, preferred: tuple[int, int]) -> bool:
    """Is ``local_hour`` inside the inclusive preferred range?

    ``(5, 21)`` is 05..21. A range whose start is after its end wraps past
    midnight: ``(20, 4)`` is 20..23 plus 0..4.
    """

    start, end = preferred
    if start <= end:
        return start <= local_hour <= end
    return local_hour >= start or local_hour <= end


def best_windows(
    location: LocationConfig, hourly: Sequence[HourlyScore], cfg: ScoringConfig
) -> list[FishingWindow]:
    """All valid rolling windows, best score first."""

    n = max(1, int(cfg.window_hours))
    weights = triangular_weights(n)
    wsum = sum(weights)
    pref = cfg.preferred_hours
    fine_times = [h.time_utc for h in hourly if h.marine_source == "fine"]
    last_fine = max(fine_times) if fine_times else None

    windows: list[FishingWindow] = []
    for run in _runs(hourly):
        for i in range(len(run) - n + 1):
            block = run[i : i + n]
            if pref is not None and not all(
                in_preferred_hours(local_hour_of(h.time_utc, location.timezone), pref)
                for h in block
            ):
                continue
            # _runs() guarantees every block hour has a non-None score.
            block_scores: list[float] = [h.score for h in block if h.score is not None]
            score = sum(w * s for w, s in zip(weights, block_scores, strict=True)) / wsum
            windows.append(
                FishingWindow(
                    start_utc=block[0].time_utc,
                    end_utc=block[-1].time_utc + _HOUR,
                    score=score,
                    confidence=(
                        Confidence.FULL
                        if all(h.confidence is Confidence.FULL for h in block)
                        else Confidence.OUTLOOK
                    ),
                    coverage_notes=coverage_notes(block, last_fine),
                )
            )
    windows.sort(key=lambda w: w.score, reverse=True)
    return windows


def _overlaps(a: FishingWindow, b: FishingWindow) -> bool:
    return a.start_utc < b.end_utc and b.start_utc < a.end_utc


def coverage_notes(block: Sequence[HourlyScore], last_fine: datetime | None) -> tuple[str, ...]:
    """Plain-language reasons a window's inputs are not the full set.

    ``last_fine`` is the last hour of the whole forecast with fine marine data,
    which tells "the fine forecast has ended" apart from "it never arrived".
    """

    notes: list[str] = []
    marine = [h.marine_source for h in block]
    if all(m is None for m in marine):
        notes.append("No swell forecast for this session")
    elif any(m == "fine" for m in marine) and any(m != "fine" for m in marine):
        notes.append("Fine swell forecast ends during this session")
    elif not any(m == "fine" for m in marine):
        if last_fine is not None and last_fine < block[0].time_utc:
            notes.append("Fine swell forecast ends before this session")
        else:
            notes.append("Fine swell forecast unavailable")
        if any(m is None for m in marine):
            notes.append("Swell missing for part of this session")

    tide = [h.tide_source for h in block]
    if all(t is None for t in tide):
        notes.append("No tide forecast for this session")
    else:
        stations = sorted(
            {h.tide_station for h in block if h.tide_source == "harmonic" and h.tide_station}
        )
        if stations:
            notes.append(f"Tide estimated from {', '.join(stations)}")
        if any(t is None for t in tide):
            notes.append("Tide missing for part of this session")
    return tuple(notes)


def _weighted(block: Sequence[HourlyScore], comp: Component) -> list[float]:
    """Component values from hours where it actually carried weight in the score."""

    out: list[float] = []
    for h in block:
        value = getattr(h.components, comp.value)
        if value is not None and h.weights_used.get(comp, 0.0) > 0:
            out.append(float(value))
    return out


def _contribution(block: Sequence[HourlyScore], comp: Component) -> float:
    """Ranking key from docs/scoring.md §13: component weight × (score − 60),
    averaged over the block (0 where the component carried no weight)."""

    total = 0.0
    for h in block:
        value = getattr(h.components, comp.value)
        if value is not None:
            total += h.weights_used.get(comp, 0.0) * (float(value) - 60.0)
    return total / len(block) if block else 0.0


def _highlights(block: Sequence[HourlyScore], tz: str) -> tuple[str, ...]:
    """Why this window: conditions that contributed to its score, strongest first.

    A condition is only cited when its component was weighted in the score (an
    outlook hour's fallback tide is computed but carries no weight, so it never
    appears here). Ordered by weight × (score − 60) as docs/scoring.md §13
    specifies, so the first two are the conditions that most lifted the pick.
    """

    found: list[tuple[float, str]] = []
    winds = _weighted(block, Component.WIND)
    if (
        winds
        and sum(winds) / len(winds) >= 80
        and any(h.wind_class is not None and "offshore" in h.wind_class.value for h in block)
    ):
        found.append((_contribution(block, Component.WIND), "Light offshore wind"))
    solunar_hours = [h for h in block if h.weights_used.get(Component.SOLUNAR, 0.0) > 0]
    if any(h.inside_major for h in solunar_hours):
        found.append((_contribution(block, Component.SOLUNAR), "Major solunar period"))
    elif any(h.inside_minor for h in solunar_hours):
        found.append((_contribution(block, Component.SOLUNAR), "Minor solunar period"))
    tides = _weighted(block, Component.TIDE)
    if tides and sum(tides) / len(tides) >= 80:
        found.append((_contribution(block, Component.TIDE), "Strong tide through the window"))
    suns = [
        (h.components.sun, local_hour_of(h.time_utc, tz))
        for h in block
        if h.components.sun is not None and h.weights_used.get(Component.SUN, 0.0) > 0
    ]
    if any(v >= 90 for v, _ in suns):
        hour = next(hr for v, hr in suns if v >= 90)
        label = "Overlaps sunrise" if hour < 12 else "Overlaps sunset"
        found.append((_contribution(block, Component.SUN), label))
    swells = _weighted(block, Component.SWELL)
    if swells and sum(swells) / len(swells) >= 85:
        found.append((_contribution(block, Component.SWELL), "Clean swell"))
    # sorted() is stable: equal contributions keep the fixed order above.
    found.sort(key=lambda item: item[0], reverse=True)
    return tuple(label for _, label in found[:4])


def window_hours_of(
    window: FishingWindow, hour_by_time: Mapping[datetime, HourlyScore]
) -> list[HourlyScore]:
    """The hourly rows a window was built from, in time order."""

    count = int((window.end_utc - window.start_utc) / _HOUR)
    times = (window.start_utc + i * _HOUR for i in range(count))
    return [hour_by_time[t] for t in times if t in hour_by_time]


def window_highlights(
    window: FishingWindow, hour_by_time: Mapping[datetime, HourlyScore], tz: str
) -> tuple[str, ...]:
    return _highlights(window_hours_of(window, hour_by_time), tz)


def summarise_days(
    location: LocationConfig,
    hourly: Sequence[HourlyScore],
    windows: Sequence[FishingWindow],
    astro_by_date: Mapping[date, AstroDay],
    cfg: ScoringConfig,
    now_utc: datetime | None = None,
) -> list[DailyForecast]:
    """One row per local day. With ``now_utc``, only windows that have not yet
    started (start strictly after ``now_utc``) count — a day's "best remaining
    window" — and days before ``now_utc``'s local date are dropped. Hourly
    readings are not affected."""

    tz = location.timezone
    by_day: dict[date, list[HourlyScore]] = {}
    for h in hourly:
        by_day.setdefault(local_date_of(h.time_utc, tz), []).append(h)

    today = local_date_of(now_utc, tz) if now_utc is not None else None
    hour_by_time = {h.time_utc: h for h in hourly}
    days: list[DailyForecast] = []
    for day in sorted(by_day):
        if today is not None and day < today:
            continue
        all_day_windows = [w for w in windows if local_date_of(w.start_utc, tz) == day]
        day_windows = (
            [w for w in all_day_windows if w.start_utc > now_utc]
            if now_utc is not None
            else all_day_windows
        )
        best = day_windows[0] if day_windows else None
        second = next((w for w in day_windows[1:] if best and not _overlaps(w, best)), None)

        prime = [h for h in by_day[day] if 6 <= local_hour_of(h.time_utc, tz) <= 21]
        full = sum(1 for h in prime if h.confidence is Confidence.FULL)
        confidence = (
            Confidence.FULL
            if prime and full / len(prime) >= cfg.day_full_hours_fraction
            else Confidence.OUTLOOK
        )

        if best is None:
            score = None
        elif second is not None and cfg.daily_second_window_weight > 0:
            w = cfg.daily_second_window_weight
            score = best.score * (1.0 - w) + second.score * w
        else:
            score = best.score
        highlights = window_highlights(best, hour_by_time, tz) if best is not None else ()

        astro = astro_by_date.get(day)
        days.append(
            DailyForecast(
                date_local=day,
                score=score,
                rating=rating_for(score),
                confidence=confidence,
                best_window=best,
                second_window=second,
                sunrise_local=hhmm_local(astro.sunrise_utc if astro else None, tz),
                sunset_local=hhmm_local(astro.sunset_utc if astro else None, tz),
                highlights=highlights,
                no_remaining_window=bool(all_day_windows) and not day_windows,
            )
        )
    return days


def _recommendation(
    window: FishingWindow | None, hour_by_time: Mapping[datetime, HourlyScore], tz: str
) -> Recommendation | None:
    if window is None:
        return None
    return Recommendation(
        window=window,
        rating=rating_for(window.score),
        highlights=window_highlights(window, hour_by_time, tz),
    )


def recommend(
    windows: Iterable[FishingWindow],
    hourly: Sequence[HourlyScore],
    now_utc: datetime,
    tz: str,
    min_score: float,
    carried: FishingWindow | None = None,
) -> tuple[Recommendation | None, Recommendation | None, Recommendation | None]:
    """Return ``(next_session, best_in_forecast, underway)`` as of ``now_utc``.

    - ``underway``: ``carried`` (the previously recommended next session) when
      it has started and not yet ended. While it runs, the next session is the
      earliest qualifying window starting at or after its end, so the card never
      recommends a session that overlaps the one in progress.
    - ``next_session``: the earliest upcoming window (also starting no earlier
      than the underway session's end) scoring at least ``min_score``.
    - ``best_in_forecast``: the highest-scoring upcoming window with full
      coverage; if none has full coverage, the best outlook window (its
      ``confidence`` labels it).

    "Upcoming" means starting strictly after ``now_utc``: a window starting
    exactly now has started. The view therefore changes *at* each window start,
    which is when :func:`core.next_view_change` schedules the recheck.

    Ties go to the earlier window, so the result is deterministic.
    """

    ordered = sorted(windows, key=lambda w: w.start_utc)
    hour_by_time = {h.time_utc: h for h in hourly}

    underway = (
        carried if carried is not None and carried.start_utc <= now_utc < carried.end_utc else None
    )
    upcoming = [w for w in ordered if w.start_utc > now_utc]
    floor = underway.end_utc if underway is not None else now_utc
    next_window = next((w for w in upcoming if w.start_utc >= floor and w.score >= min_score), None)

    full = [w for w in upcoming if w.confidence is Confidence.FULL]
    pool = full or upcoming
    # max() keeps the first of equal scores, and ``pool`` is in start order.
    best_window = max(pool, key=lambda w: w.score) if pool else None

    return (
        _recommendation(next_window, hour_by_time, tz),
        _recommendation(best_window, hour_by_time, tz),
        _recommendation(underway, hour_by_time, tz),
    )
