"""Emit a card fixture for tools/card-preview/preview.html.

    python tools/card-preview/dump_fixture.py [--now 2026-09-10T02:00:00+00:00]

Builds forecasts from the committed Open-Meteo captures in tests/fixtures/ via
the HA-free core and writes card-fixture.json next to this script:

    {
      "spots": [
        { "entity_id": ..., "state": {...best_fishing_day attributes...},
          "hourly": {...fishing_forecast/hourly payload...} },
        ...
      ]
    }

Two preview spots, both from the same Mindarie capture: the real one, and a
"no marine" copy with both marine feeds removed (exercises the spot selector,
coverage notes and the marine-outage status). They are preview stand-ins, not
real locations. Runs in the plain .venv (no Home Assistant needed).
"""

from __future__ import annotations

import argparse
from dataclasses import replace
from datetime import datetime
import json
from pathlib import Path
import sys

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[1]
FIXTURES = ROOT / "tests" / "fixtures"
sys.path.insert(0, str(ROOT))

from custom_components.fishing_forecast.core import build_forecast, view_at  # noqa: E402
from custom_components.fishing_forecast.models import LocationConfig  # noqa: E402
from custom_components.fishing_forecast.profiles import scoring_config_for  # noqa: E402
from custom_components.fishing_forecast.serialize import (  # noqa: E402
    bundle_full,
    health_to_dict,
    view_to_dict,
)

# Matches tests/integration/conftest.py's Mindarie config entry.
LOCATION = LocationConfig(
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
DEFAULT_NOW = "2026-09-10T02:00:00+00:00"  # 10:00 Perth, the capture morning


def _load(name: str) -> dict:
    return json.loads((FIXTURES / name).read_text(encoding="utf-8"))


def _spot(entity_id: str, entry_id: str, location: LocationConfig, now: datetime, *, marine: bool):
    bundle = build_forecast(
        location,
        _load("weather_mindarie.json"),
        _load("marine_mindarie.json") if marine else None,
        _load("marine_mindarie_gfswave.json") if marine else None,
        scoring_config_for("beach_sport"),
        days=14,
        now_utc=now,
    )
    view = view_at(bundle, now)
    best = view.best_in_forecast
    # Mirrors sensor._best_day_attrs + the status fields FishingForecastSensor adds.
    state = {
        "friendly_name": f"{location.name} Best fishing day",
        "score": round(best.window.score, 1) if best else None,
        "rating": best.rating.value if best else None,
        "confidence": best.window.confidence.value if best else None,
        **view_to_dict(view),
        "health": health_to_dict(bundle),
        "entry_id": entry_id,
        "update_ok": True,
        "update_error": None,
        "last_attempt": now.isoformat(),
        "update_interval_minutes": 30,
    }
    return {
        "entity_id": entity_id,
        "state_value": state["best_in_forecast"]["date"] if state["best_in_forecast"] else None,
        "state": state,
        "hourly": {**bundle_full(bundle), "entry_id": entry_id},
    }


def main() -> None:
    parser = argparse.ArgumentParser()
    parser.add_argument(
        "--now", default=DEFAULT_NOW, help="UTC ISO instant to view the forecast at"
    )
    args = parser.parse_args()
    now = datetime.fromisoformat(args.now)

    spots = [
        _spot("sensor.mindarie_best_fishing_day", "preview-mindarie", LOCATION, now, marine=True),
        _spot(
            "sensor.preview_no_marine_best_fishing_day",
            "preview-no-marine",
            replace(LOCATION, id="preview-no-marine", name="Preview (no marine)"),
            now,
            marine=False,
        ),
    ]
    out = HERE / "card-fixture.json"
    out.write_text(json.dumps({"now": now.isoformat(), "spots": spots}, indent=2), encoding="utf-8")
    print(f"wrote {out.relative_to(ROOT)} ({len(spots)} spots, as of {now.isoformat()})")


if __name__ == "__main__":
    main()
