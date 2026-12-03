"""Coverage replay — how outlook weighting and missing inputs move the rankings.

    python tools/coverage_replay.py                       # all profiles, saved fixtures
    python tools/coverage_replay.py --profile estuary_marina --now 2026-09-10T02:00Z

docs/improvement-plan.md §2 item 5. Replays the saved Mindarie captures in
tests/fixtures/ through the production path (core.build_forecast + view_at) under
three variants and reports what moves:

  current      the profile as shipped: outlook hours drop tide (fallback tide is
               computed but carries no weight).
  tide         candidate: outlook hours also weight the fallback (harmonic) tide,
               at the profile's own full-forecast tide weight.
  no-marine    the current weights with both marine feeds deliberately missing.

For each it prints every day's best remaining window and score, the daily rank
order, and the score step across the coverage boundary (last full hour -> first
outlook hour), where a source transition can cause an abrupt rank change.

Evidence only: it does not change any default. HA-free; stdlib + the core.
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import UTC, datetime
from itertools import pairwise
import json
from pathlib import Path
import sys

ROOT = Path(__file__).resolve().parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT))

from custom_components.fishing_forecast.core import build_forecast, view_at  # noqa: E402
from custom_components.fishing_forecast.models import (  # noqa: E402
    Component,
    Confidence,
    ForecastBundle,
    LocationConfig,
    ScoringConfig,
)
from custom_components.fishing_forecast.profiles import PROFILES, scoring_config_for  # noqa: E402
from custom_components.fishing_forecast.util import hhmm_local  # noqa: E402

# Matches tests/conftest.py's Mindarie fixture location.
MINDARIE = LocationConfig(
    id="mindarie",
    name="Mindarie",
    latitude=-31.69,
    longitude=115.70,
    marine_latitude=-31.72,
    marine_longitude=115.55,
    coast_bearing=270.0,
    timezone="Australia/Perth",
    elevation_m=6.0,
)


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _tide_candidate(cfg: ScoringConfig) -> ScoringConfig:
    outlook = dict(cfg.outlook_weights)
    outlook[Component.TIDE] = cfg.full_weights.get(Component.TIDE, 0.0)
    total = sum(outlook.values())
    return replace(cfg, outlook_weights={c: w / total for c, w in outlook.items()})


def _build(cfg: ScoringConfig, now: datetime, *, marine: bool) -> ForecastBundle:
    return build_forecast(
        MINDARIE,
        _load("weather_mindarie.json"),
        _load("marine_mindarie.json") if marine else None,
        _load("marine_mindarie_gfswave.json") if marine else None,
        cfg,
        days=14,
        now_utc=now,
    )


def _boundary_step(bundle: ForecastBundle) -> str:
    hours = list(bundle.hourly)
    for prev, cur in pairwise(hours):
        if prev.confidence is Confidence.FULL and cur.confidence is Confidence.OUTLOOK:
            if prev.score is None or cur.score is None:
                return "n/a"
            when = cur.time_utc.astimezone(UTC).isoformat()
            return f"{prev.score:.1f} -> {cur.score:.1f} ({cur.score - prev.score:+.1f}) at {when}"
    return "no full->outlook boundary"


def _report(label: str, bundle: ForecastBundle, now: datetime) -> list[str]:
    view = view_at(bundle, now)
    tz = MINDARIE.timezone
    print(f"\n  [{label}] boundary step: {_boundary_step(bundle)}")
    print(f"  {'day':<11} {'window':<12} {'score':>6}  coverage")
    for d in view.daily:
        w = d.best_window
        span = f"{hhmm_local(w.start_utc, tz)}-{hhmm_local(w.end_utc, tz)}" if w else "-"
        score = f"{w.score:6.1f}" if w else "     -"
        cov = w.confidence.value if w else "-"
        print(f"  {d.date_local.isoformat():<11} {span:<12} {score}  {cov}")
    ranked = sorted(
        (d for d in view.daily if d.best_window), key=lambda d: d.best_window.score, reverse=True
    )
    best = view.best_in_forecast
    nxt = view.next_session
    print(
        "  best in forecast:",
        f"{best.window.start_utc.isoformat()} {best.window.score:.1f}" if best else "none",
        "| next session:",
        f"{nxt.window.start_utc.isoformat()} {nxt.window.score:.1f}" if nxt else "none",
    )
    return [d.date_local.isoformat() for d in ranked]


def _moves(base: list[str], other: list[str]) -> str:
    pos = {day: i for i, day in enumerate(base)}
    changes = [
        f"{day[5:]} {pos[day] + 1}->{i + 1}"
        for i, day in enumerate(other)
        if day in pos and pos[day] != i
    ]
    return ", ".join(changes) if changes else "no change"


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--profile", choices=sorted(PROFILES), action="append")
    parser.add_argument("--now", default="2026-09-10T02:00:00+00:00", help="UTC ISO instant")
    args = parser.parse_args()
    now = datetime.fromisoformat(args.now.replace("Z", "+00:00"))

    for profile in args.profile or sorted(PROFILES):
        cfg = scoring_config_for(profile)
        print(f"\n=== {profile} (as of {now.isoformat()}) ===")
        base = _report("current", _build(cfg, now, marine=True), now)
        tide = _report("tide", _build(_tide_candidate(cfg), now, marine=True), now)
        gone = _report("no-marine", _build(cfg, now, marine=False), now)
        print(f"\n  day-rank moves vs current  tide: {_moves(base, tide)}")
        print(f"                        no-marine: {_moves(base, gone)}")


if __name__ == "__main__":
    main()
