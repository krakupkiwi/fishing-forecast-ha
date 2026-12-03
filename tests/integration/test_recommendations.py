"""Release 1: sensors share one view, and it moves on between source refreshes."""

from __future__ import annotations

from datetime import datetime, timedelta
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import async_fire_time_changed

from tests.integration.conftest import setup_integration

NEXT = "sensor.mindarie_next_fishing_session"
BEST_DAY = "sensor.mindarie_best_fishing_day"
BEST_WINDOW = "sensor.mindarie_best_fishing_window"
SCORE = "sensor.mindarie_fishing_score"


def _ts(value: str) -> datetime:
    return datetime.fromisoformat(value)


async def test_sensors_agree_with_the_card_summary(
    hass: HomeAssistant, config_entry, mock_open_meteo
) -> None:
    await setup_integration(hass, config_entry)

    card = hass.states.get(BEST_DAY)
    nxt = hass.states.get(NEXT)
    score = hass.states.get(SCORE)
    window = hass.states.get(BEST_WINDOW)
    assert card and nxt and score and window

    # Next session: the sensor state is the same start the card is given.
    rec = card.attributes["next_session"]
    assert rec is not None
    assert _ts(nxt.state) == _ts(rec["start"])
    assert nxt.attributes["end"] == rec["end"]
    assert nxt.attributes["score"] == rec["score"]
    assert rec["score"] >= 60

    # Best in forecast: score / window / day sensors all describe it.
    best = card.attributes["best_in_forecast"]
    assert best is not None
    assert float(score.state) == best["score"]
    assert window.state == f"{best['start_local']}-{best['end_local']}"
    assert card.state == best["date"]
    assert window.attributes["start"] == best["start"]

    assert card.attributes["timezone"] == "Australia/Perth"
    assert card.attributes["generated"]
    now = datetime.fromisoformat(card.attributes["as_of"])
    assert _ts(best["start"]) >= now
    assert _ts(rec["start"]) >= now


async def test_started_window_expires_without_a_refresh(
    hass: HomeAssistant, config_entry, mock_open_meteo, freezer: Any
) -> None:
    # Longest refresh interval, so only the boundary timer can move the view.
    hass.config_entries.async_update_entry(config_entry, options={"update_interval_minutes": 180})
    await setup_integration(hass, config_entry)
    first = hass.states.get(NEXT)
    assert first is not None
    start = _ts(first.state)
    assert start - dt_util.utcnow() < timedelta(minutes=179)
    fetches = mock_open_meteo["weather"].call_count

    # Jump to just after the recommended session starts — sooner than the next
    # scheduled source refresh — and let the boundary timer fire.
    target = start + timedelta(minutes=1)
    freezer.move_to(target)
    async_fire_time_changed(hass, target)
    await hass.async_block_till_done()
    assert mock_open_meteo["weather"].call_count == fetches  # no refresh happened

    after = hass.states.get(NEXT)
    assert after is not None
    assert after.state in ("unknown", "unavailable") or _ts(after.state) >= target
    underway = after.attributes["underway"]
    assert underway is not None
    assert _ts(underway["start"]) == start
    # The next session never overlaps the one underway.
    if after.state not in ("unknown", "unavailable"):
        assert _ts(after.state) >= _ts(underway["end"])

    card = hass.states.get(BEST_DAY)
    assert card is not None
    best = card.attributes["best_in_forecast"]
    assert best is None or _ts(best["start"]) >= target


async def test_underway_session_survives_a_refresh(
    hass: HomeAssistant, config_entry, mock_open_meteo, freezer: Any
) -> None:
    await setup_integration(hass, config_entry)
    first = hass.states.get(NEXT)
    assert first is not None
    start = _ts(first.state)

    target = start + timedelta(minutes=5)
    freezer.move_to(target)
    async_fire_time_changed(hass, target)
    await hass.async_block_till_done()

    await config_entry.runtime_data.async_refresh()
    await hass.async_block_till_done()

    after = hass.states.get(NEXT)
    assert after is not None
    assert after.attributes["underway"] is not None
    assert _ts(after.attributes["underway"]["start"]) == start


async def test_tide_sensors(hass: HomeAssistant, config_entry, mock_open_meteo) -> None:
    await setup_integration(hass, config_entry)
    card = hass.states.get(BEST_DAY)
    assert card is not None
    for entity_id, kind in (
        ("sensor.mindarie_next_high_tide", "high"),
        ("sensor.mindarie_next_low_tide", "low"),
    ):
        state = hass.states.get(entity_id)
        assert state is not None, entity_id
        assert _ts(state.state) > dt_util.utcnow()
        assert card.attributes[f"next_{kind}_tide"]["time"] == _ts(state.state).isoformat()
        assert isinstance(state.attributes["height_m"], float)
        assert state.attributes["source"]["datum"]


async def test_failed_refresh_keeps_forecast_and_reports_it(
    hass: HomeAssistant, config_entry, mock_open_meteo
) -> None:
    from custom_components.fishing_forecast.api._common import OpenMeteoError

    await setup_integration(hass, config_entry)
    coordinator = config_entry.runtime_data
    generated = hass.states.get(BEST_DAY).attributes["generated"]

    mock_open_meteo["weather"].side_effect = OpenMeteoError("weather down")
    await coordinator.async_refresh()
    await hass.async_block_till_done()

    card = hass.states.get(BEST_DAY)
    assert card is not None
    assert card.state not in ("unavailable", "unknown")
    assert card.attributes["update_ok"] is False
    assert "weather down" in card.attributes["update_error"]
    assert card.attributes["generated"] == generated  # last good forecast kept

    # recovery
    mock_open_meteo["weather"].side_effect = _weather_ok(mock_open_meteo)
    await coordinator.async_refresh()
    await hass.async_block_till_done()
    card = hass.states.get(BEST_DAY)
    assert card is not None
    assert card.attributes["update_ok"] is True
    assert card.attributes["update_error"] is None


def _weather_ok(mocks: dict[str, Any]) -> Any:
    from tests.integration.conftest import _load

    payload = _load("weather_mindarie.json")

    async def get_weather(_self: Any, *_a: Any, **_k: Any) -> dict[str, Any]:
        return payload

    return get_weather
