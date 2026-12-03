"""DataUpdateCoordinator: fetch Open-Meteo, run the core engine, expose a bundle.

The coordinator owns all I/O and the executor hop for ``ephem``. The scoring core
(``core.build_forecast``) stays pure and synchronous.

It also owns the *view* the sensors (and, through them, the card) show: next
session, best in forecast, underway session and the remaining-window daily rows.
That depends on the clock, so it is recomputed after every refresh **and** at the
next hourly boundary between refreshes — a window that has started stops being
offered as upcoming even if a source refresh is late.
"""

from __future__ import annotations

import asyncio
from datetime import datetime, timedelta
from functools import partial
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.event import async_track_point_in_utc_time
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api._common import OpenMeteoError
from .api.client import OpenMeteoClient
from .const import DOMAIN
from .core import build_forecast, next_view_change, view_at
from .entry_data import (
    forecast_days,
    location_from_entry,
    profile_name,
    scoring_from_entry,
    update_minutes,
)
from .models import FishingWindow, ForecastBundle, ForecastView

_LOGGER = logging.getLogger(__name__)

type FishingForecastConfigEntry = ConfigEntry[FishingForecastCoordinator]


class FishingForecastCoordinator(DataUpdateCoordinator[ForecastBundle]):
    """Polls Open-Meteo and produces a :class:`ForecastBundle` per location."""

    config_entry: FishingForecastConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: FishingForecastConfigEntry,
        client: OpenMeteoClient,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            name=f"{DOMAIN} {entry.title}",
            config_entry=entry,
            update_interval=timedelta(minutes=update_minutes(entry.options)),
            # Every refresh carries a new generation time, which the sensors and
            # card show as the forecast age, so listeners always update.
            always_update=True,
        )
        self._client = client
        self.location = location_from_entry(entry.data, entry.options)
        self.profile = profile_name(entry.data, entry.options)
        self._forecast_days = forecast_days(entry.data)
        self.view: ForecastView | None = None
        self.update_minutes = update_minutes(entry.options)
        self.last_attempt_utc: datetime | None = None
        # The last recommended next session; shown as underway while it runs.
        self._carried: FishingWindow | None = None
        self._unsub_tick: CALLBACK_TYPE | None = None

    async def _async_update_data(self) -> ForecastBundle:
        self.last_attempt_utc = dt_util.utcnow()
        loc = self.location
        days = self._forecast_days

        weather_task = self._client.async_get_weather(
            loc.latitude, loc.longitude, loc.timezone, min(days + 2, 16)
        )
        marine_fine_task = self._client.async_get_marine(
            loc.marine_latitude, loc.marine_longitude, loc.timezone, 16
        )
        marine_ext_task = self._client.async_get_marine(
            loc.marine_latitude, loc.marine_longitude, loc.timezone, 16, extended=True
        )
        weather, marine_fine, marine_ext = await asyncio.gather(
            weather_task, marine_fine_task, marine_ext_task, return_exceptions=True
        )

        if isinstance(weather, BaseException):
            # No weather => nothing to score. Coordinator keeps the last good bundle.
            raise UpdateFailed(f"weather fetch failed: {weather}") from weather

        marine_fine_payload = _payload_or_none(marine_fine, "marine (fine)")
        marine_ext_payload = _payload_or_none(marine_ext, "marine (extended)")

        scoring = scoring_from_entry(self.config_entry.options, self.config_entry.data)
        try:
            return await self.hass.async_add_executor_job(
                partial(
                    build_forecast,
                    loc,
                    weather,
                    marine_fine_payload,
                    marine_ext_payload,
                    scoring,
                    days=days,
                    now_utc=dt_util.utcnow(),
                )
            )
        except OpenMeteoError as err:
            raise UpdateFailed(f"forecast build failed: {err}") from err

    # ---- time-dependent view -------------------------------------------------

    @callback
    def async_update_listeners(self) -> None:
        """Recompute the view before every listener update (refresh or tick)."""

        self._recompute_view()
        super().async_update_listeners()

    def _recompute_view(self) -> None:
        if self.data is None:
            self.view = None
            return
        now = dt_util.utcnow()
        view = view_at(self.data, now, self._carried)
        self.view = view
        # Carry whatever the angler is currently being told: the underway
        # session while it runs, otherwise the next session.
        if view.underway is not None:
            self._carried = view.underway.window
        elif view.next_session is not None:
            self._carried = view.next_session.window
        else:
            self._carried = None
        self._schedule_tick(now)

    def _schedule_tick(self, now: datetime) -> None:
        if self._unsub_tick is not None:
            self._unsub_tick()
            self._unsub_tick = None
        when = next_view_change(self.data, now) if self.data is not None else None
        if when is not None:
            self._unsub_tick = async_track_point_in_utc_time(self.hass, self._async_tick, when)

    @callback
    def _async_tick(self, _now: datetime) -> None:
        self._unsub_tick = None
        self.async_update_listeners()

    async def async_shutdown(self) -> None:
        if self._unsub_tick is not None:
            self._unsub_tick()
            self._unsub_tick = None
        await super().async_shutdown()


def _payload_or_none(result: Any, label: str) -> dict[str, Any] | None:
    if isinstance(result, BaseException):
        _LOGGER.warning("%s fetch failed, continuing without it: %s", label, result)
        return None
    return result
