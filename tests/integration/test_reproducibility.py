"""Release 3 acceptance: same inputs give the same scores on a fresh install as on
an existing one, and forecasting never reads the fishing-session store."""

from __future__ import annotations

from datetime import datetime
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store

from custom_components.fishing_forecast.core import build_forecast
from custom_components.fishing_forecast.entry_data import (
    forecast_days,
    location_from_entry,
    scoring_from_entry,
)
from custom_components.fishing_forecast.feedback import _STORE_KEY
from tests.integration.conftest import FIXTURE_NOW, setup_integration

_FIXTURES = Path(__file__).parents[1] / "fixtures"

# An "existing install": sessions already logged, including one whose model
# snapshot carries scores that differ from what the fixtures produce.
_EXISTING_SESSIONS = [
    {
        "logged_utc": "2026-09-01T10:00:00+00:00",
        "at_utc": "2026-09-01T09:00:00+00:00",
        "result": "excellent",
        "species": "tailor",
        "notes": None,
        "location": "Mindarie",
        "profile": "beach_sport",
        "model": {"score": 99.0, "rating": "exceptional", "wind_speed_kmh": 1.0},
    },
    {
        "logged_utc": "2026-09-05T10:00:00+00:00",
        "at_utc": "2026-09-05T09:00:00+00:00",
        "result": "poor",
        "species": None,
        "notes": "blown out",
    },
]


def _fresh_core_bundle(config_entry):
    """The forecast a brand-new install computes: the pure core, no HA state."""

    def load(name: str) -> dict[str, Any]:
        return json.loads((_FIXTURES / name).read_text(encoding="utf-8"))

    return build_forecast(
        location_from_entry(config_entry.data, config_entry.options),
        load("weather_mindarie.json"),
        load("marine_mindarie.json"),
        load("marine_mindarie_gfswave.json"),
        scoring_from_entry(config_entry.options, config_entry.data),
        days=forecast_days(config_entry.data),
        now_utc=datetime.fromisoformat(FIXTURE_NOW),
    )


async def test_existing_session_store_never_read_and_scores_match_fresh(
    hass: HomeAssistant, config_entry, mock_open_meteo, hass_storage
) -> None:
    hass_storage[_STORE_KEY] = {"version": 1, "key": _STORE_KEY, "data": _EXISTING_SESSIONS}

    loaded: list[str] = []
    real_load = Store.async_load

    async def spy(self: Store, *args: Any, **kwargs: Any) -> Any:
        loaded.append(self.key)
        return await real_load(self, *args, **kwargs)

    with patch.object(Store, "async_load", spy):
        await setup_integration(hass, config_entry)
        coordinator = config_entry.runtime_data
        await coordinator.async_refresh()
        await hass.async_block_till_done()

        assert _STORE_KEY not in loaded

        existing = coordinator.data
        fresh = _fresh_core_bundle(config_entry)
        assert existing == fresh
        assert [h.score for h in existing.hourly] == [h.score for h in fresh.hourly]
        assert existing.windows == fresh.windows

        # Logging a session does read the store (that is its job) but must not
        # change the forecast.
        before = coordinator.data
        await hass.services.async_call(
            "fishing_forecast",
            "log_session",
            {"result": "good", "at": existing.hourly[5].time_utc.isoformat()},
            blocking=True,
        )
        assert _STORE_KEY in loaded  # the spy does see reads of this store
        await coordinator.async_refresh()
        await hass.async_block_till_done()
        assert coordinator.data == before

    assert len(hass_storage[_STORE_KEY]["data"]) == 3
