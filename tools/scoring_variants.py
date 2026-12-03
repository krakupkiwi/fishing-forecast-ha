"""Scoring variants — how much each input moves the rankings.

    python tools/scoring_variants.py                         # beach_sport, saved fixtures
    python tools/scoring_variants.py --profile calm_water --now 2026-09-12T00:00Z

docs/improvement-plan.md §4 "Compare simpler scoring variants". Replays the saved
Mindarie captures through the production path (core.build_forecast + view_at:
same window selection, coverage rules and tide fallback as the integration) with
the profile's weights replaced by:

  full            the profile as shipped
  weather-only    wind, rain, pressure only
  weather+tide    wind, rain, pressure, tide (tide only where it is weighted
                  today: full-coverage hours)
  no-solunar      full minus solunar
  no-pressure     full minus pressure
  fallback-tide   full, plus the harmonic (fallback) tide weighted in outlook
                  hours at the profile's full-forecast tide weight

Weights are renormalised to sum 1 in both the full and outlook sets. For each
variant it reports which day's best window changed (time or rank), the best-in-
forecast and next-session picks, and the mean absolute change in window score.
Evidence only: it changes no default. HA-free; stdlib + the core.
"""

from __future__ import annotations

import argparse
from collections.abc import Iterable
from dataclasses import replace
from datetime import datetime
from pathlib import Path
import sys
from zoneinfo import ZoneInfo

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "tools"))

from coverage_replay import MINDARIE, _build, _tide_candidate  # noqa: E402

from custom_components.fishing_forecast.core import view_at  # noqa: E402
from custom_components.fishing_forecast.models import (  # noqa: E402
    Component,
    ForecastView,
    ScoringConfig,
)
from custom_components.fishing_forecast.profiles import PROFILES, scoring_config_for  # noqa: E402
from custom_components.fishing_forecast.util import hhmm_local  # noqa: E402

_WEATHER = (Component.WIND, Component.RAIN, Component.PRESSURE)


def _keep(cfg: ScoringConfig, keep: Iterable[Component]) -> ScoringConfig:
    wanted = set(keep)

    def norm(weights: dict[Component, float]) -> dict[Component, float]:
        kept = {c: w for c, w in weights.items() if c in wanted and w > 0}
        total = sum(kept.values())
        return {c: w / total for c, w in kept.items()}

    return replace(
        cfg,
        full_weights=norm(dict(cfg.full_weights)),
        outlook_weights=norm(dict(cfg.outlook_weights)),
    )


def _without(cfg: ScoringConfig, drop: Component) -> ScoringConfig:
    return _keep(cfg, [c for c in Component if c is not drop])


def variants(cfg: ScoringConfig) -> dict[str, ScoringConfig]:
    return {
        "full": cfg,
        "weather-only": _keep(cfg, _WEATHER),
        "weather+tide": _keep(cfg, (*_WEATHER, Component.TIDE)),
        "no-solunar": _without(cfg, Component.SOLUNAR),
        "no-pressure": _without(cfg, Component.PRESSURE),
        "fallback-tide": _tide_candidate(cfg),
    }


def _pick(view: ForecastView, which: str) -> str:
    rec = view.best_in_forecast if which == "best" else view.next_session
    if rec is None:
        return "none"
    w = rec.window
    tz = MINDARIE.timezone
    day = w.start_utc.astimezone(ZoneInfo(tz)).strftime("%d %b")
    return f"{day} {hhmm_local(w.start_utc, tz)} ({w.score:.1f})"


def _days(view: ForecastView) -> dict[str, tuple[str, float]]:
    tz = MINDARIE.timezone
    return {
        d.date_local.isoformat(): (hhmm_local(d.best_window.start_utc, tz), d.best_window.score)
        for d in view.daily
        if d.best_window is not None
    }


def _ranks(days: dict[str, tuple[str, float]]) -> dict[str, int]:
    order = sorted(days, key=lambda d: days[d][1], reverse=True)
    return {d: i + 1 for i, d in enumerate(order)}


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", choices=sorted(PROFILES), default="beach_sport")
    parser.add_argument("--now", default="2026-09-10T02:00:00+00:00", help="UTC ISO instant")
    args = parser.parse_args()
    now = datetime.fromisoformat(args.now.replace("Z", "+00:00"))

    views = {
        name: view_at(_build(cfg, now, marine=True), now)
        for name, cfg in variants(scoring_config_for(args.profile)).items()
    }
    base_days = _days(views["full"])
    base_rank = _ranks(base_days)

    print(f"profile {args.profile}, as of {now.isoformat()}, {len(base_days)} days\n")
    header = (
        f"{'variant':<14} {'best in forecast':<20} {'next session':<20} "
        f"{'days moved':>10} {'rank moves':>10} {'mean |dscore|':>13}"
    )
    print(header)
    print("-" * len(header))
    for name, view in views.items():
        days = _days(view)
        ranks = _ranks(days)
        moved = sum(1 for d in base_days if d in days and days[d][0] != base_days[d][0])
        rank_moves = sum(1 for d in base_rank if d in ranks and ranks[d] != base_rank[d])
        common = [d for d in base_days if d in days]
        mad = sum(abs(days[d][1] - base_days[d][1]) for d in common) / max(len(common), 1)
        print(
            f"{name:<14} {_pick(view, 'best'):<20} {_pick(view, 'next'):<20} "
            f"{moved:>10} {rank_moves:>10} {mad:>13.1f}"
        )

    print("\nper-day best window start (score) by variant")
    names = list(views)
    print(f"{'day':<11} " + " ".join(f"{n:>14}" for n in names))
    per = {n: _days(v) for n, v in views.items()}
    for d in base_days:
        cells = [f"{per[n][d][0]} ({per[n][d][1]:.0f})" if d in per[n] else "-" for n in names]
        print(f"{d:<11} " + " ".join(f"{c:>14}" for c in cells))


if __name__ == "__main__":
    main()
