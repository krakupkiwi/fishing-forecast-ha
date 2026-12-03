"""Sensor platform — a small, useful entity set (see docs/research.md §5.5).

The full 336-row hourly series is NOT in attributes; the card fetches it via the
``fishing_forecast/hourly`` websocket command. Only the ~14-row daily summary
rides along on the ``best_day`` sensor.

Every sensor reads the coordinator's time-dependent :class:`ForecastView`, which
is recomputed after each refresh and at each window boundary in between, so the
sensors and the card (which reads the ``best_day`` sensor) always agree:

- ``score`` / ``best_window`` / ``best_day``: the **Best in forecast** window —
  the highest-scoring upcoming window, full-coverage windows first.
- ``next_session``: the **Next session** — the earliest upcoming window rated
  Fair or better (a timestamp, so automations can trigger on it).
- ``today``: today's best remaining window.
- ``next_high_tide`` / ``next_low_tide``: the next turning points (timestamps).

When a refresh fails the sensors stay available on the last good forecast (its
windows keep expiring on schedule) and ``best_day`` reports the failure in
``update_ok`` / ``update_error``, so the card can say what went wrong.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from datetime import date, datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER
from .coordinator import FishingForecastConfigEntry, FishingForecastCoordinator
from .models import DailyForecast, ForecastView, Recommendation, TideExtremePoint
from .serialize import (
    NO_NEXT_SESSION_MESSAGE,
    health_to_dict,
    recommendation_to_dict,
    tide_info_to_dict,
    view_to_dict,
    window_to_dict,
)
from .util import hhmm_local, local_date_of


@dataclass(frozen=True, kw_only=True)
class FishingSensorDescription:
    key: str
    translation_key: str
    icon: str
    device_class: SensorDeviceClass | None = None
    state_class: SensorStateClass | None = None
    value_fn: Callable[[ForecastView], Any]
    attr_fn: Callable[[ForecastView], dict[str, Any]]


def _tz(view: ForecastView) -> str:
    return view.bundle.location.timezone


def _today(view: ForecastView) -> DailyForecast | None:
    today = local_date_of(view.now_utc, _tz(view))
    return next((d for d in view.daily if d.date_local == today), None)


def _best(view: ForecastView) -> Recommendation | None:
    return view.best_in_forecast


def _score_value(view: ForecastView) -> float | None:
    best = _best(view)
    return round(best.window.score, 1) if best else None


def _score_attrs(view: ForecastView) -> dict[str, Any]:
    best = _best(view)
    if best is None:
        return {"generated": view.bundle.generated_utc.isoformat()}
    window = recommendation_to_dict(best, _tz(view)) or {}
    return {
        "rating": best.rating.value,
        "best_day": window.get("date"),
        "confidence": best.window.confidence.value,
        "best_window": window_to_dict(best.window, _tz(view)),
        "best_window_start": window.get("start_local"),
        "best_window_end": window.get("end_local"),
        "ends_next_day": window.get("ends_next_day"),
        "highlights": list(best.highlights),
        "generated": view.bundle.generated_utc.isoformat(),
    }


def _today_value(view: ForecastView) -> float | None:
    day = _today(view)
    return round(day.score, 1) if day and day.score is not None else None


def _today_attrs(view: ForecastView) -> dict[str, Any]:
    day = _today(view)
    if day is None:
        return {}
    return {
        "rating": day.rating.value,
        "confidence": day.confidence.value,
        "best_window": window_to_dict(day.best_window, _tz(view)),
        "highlights": list(day.highlights),
        "no_remaining_window": day.no_remaining_window,
    }


def _window_value(view: ForecastView) -> str | None:
    best = _best(view)
    if best is None:
        return None
    window = window_to_dict(best.window, _tz(view)) or {}
    return f"{window['start_local']}-{window['end_local']}"


def _window_attrs(view: ForecastView) -> dict[str, Any]:
    best = _best(view)
    if best is None:
        return {}
    window = window_to_dict(best.window, _tz(view)) or {}
    return {
        "date": window["date"],
        "score": round(best.window.score, 1),
        "start": best.window.start_utc.isoformat(),
        "end": best.window.end_utc.isoformat(),
        "ends_next_day": window["ends_next_day"],
        "rating": best.rating.value,
        "confidence": best.window.confidence.value,
    }


def _best_day_value(view: ForecastView) -> date | None:
    best = _best(view)
    return local_date_of(best.window.start_utc, _tz(view)) if best else None


def _best_day_attrs(view: ForecastView) -> dict[str, Any]:
    best = _best(view)
    return {
        "score": round(best.window.score, 1) if best else None,
        "rating": best.rating.value if best else None,
        "confidence": best.window.confidence.value if best else None,
        **view_to_dict(view),
        "health": health_to_dict(view.bundle),
    }


def _next_value(view: ForecastView) -> datetime | None:
    return view.next_session.window.start_utc if view.next_session else None


def _next_attrs(view: ForecastView) -> dict[str, Any]:
    rec = view.next_session
    underway = recommendation_to_dict(view.underway, _tz(view))
    if rec is None:
        return {"message": NO_NEXT_SESSION_MESSAGE, "underway": underway}
    window = recommendation_to_dict(rec, _tz(view)) or {}
    return {
        "date": window["date"],
        "start": window["start"],
        "end": window["end"],
        "start_local": window["start_local"],
        "end_local": window["end_local"],
        "ends_next_day": window["ends_next_day"],
        "score": window["score"],
        "rating": window["rating"],
        "confidence": window["confidence"],
        "highlights": window["highlights"],
        "underway": underway,
    }


def _tide_value(point: TideExtremePoint | None) -> datetime | None:
    return point.time_utc if point else None


def _tide_attrs(view: ForecastView, point: TideExtremePoint | None) -> dict[str, Any]:
    info = tide_info_to_dict(view.bundle.tide_info)
    if point is None:
        return {"source": info}
    hour = next((h for h in view.bundle.hourly if h.time_utc >= point.time_utc), None)
    return {
        "height_m": round(point.height_m, 2),
        "local_time": hhmm_local(point.time_utc, _tz(view)),
        "date": local_date_of(point.time_utc, _tz(view)).isoformat(),
        # Source of the hourly tide around this turning point.
        "tide_source": hour.tide_source if hour else None,
        "source": info,
    }


SENSORS: tuple[FishingSensorDescription, ...] = (
    FishingSensorDescription(
        key="score",
        translation_key="score",
        icon="mdi:fish",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_score_value,
        attr_fn=_score_attrs,
    ),
    FishingSensorDescription(
        key="today",
        translation_key="today",
        icon="mdi:hook",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_today_value,
        attr_fn=_today_attrs,
    ),
    FishingSensorDescription(
        key="best_window",
        translation_key="best_window",
        icon="mdi:clock-time-four-outline",
        value_fn=_window_value,
        attr_fn=_window_attrs,
    ),
    FishingSensorDescription(
        key="best_day",
        translation_key="best_day",
        icon="mdi:calendar-star",
        device_class=SensorDeviceClass.DATE,
        value_fn=_best_day_value,
        attr_fn=_best_day_attrs,
    ),
    FishingSensorDescription(
        key="next_session",
        translation_key="next_session",
        icon="mdi:calendar-clock",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=_next_value,
        attr_fn=_next_attrs,
    ),
    FishingSensorDescription(
        key="next_high_tide",
        translation_key="next_high_tide",
        icon="mdi:waves-arrow-up",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda view: _tide_value(view.next_high_tide),
        attr_fn=lambda view: _tide_attrs(view, view.next_high_tide),
    ),
    FishingSensorDescription(
        key="next_low_tide",
        translation_key="next_low_tide",
        icon="mdi:waves-arrow-down",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda view: _tide_value(view.next_low_tide),
        attr_fn=lambda view: _tide_attrs(view, view.next_low_tide),
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: FishingForecastConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        FishingForecastSensor(coordinator, entry, description) for description in SENSORS
    )


class FishingForecastSensor(CoordinatorEntity[FishingForecastCoordinator], SensorEntity):
    _attr_has_entity_name = True
    # Bulky, card-facing attributes (only on best_day / next_session) are kept
    # out of the recorder database. Home Assistant reads this per class.
    _unrecorded_attributes = frozenset(
        {
            "days",
            "health",
            "next_session",
            "best_in_forecast",
            "underway",
            "next_high_tide",
            "next_low_tide",
            "tide",
            "source",
        }
    )

    def __init__(
        self,
        coordinator: FishingForecastCoordinator,
        entry: FishingForecastConfigEntry,
        description: FishingSensorDescription,
    ) -> None:
        super().__init__(coordinator)
        self._description = description
        self._entry_id = entry.entry_id
        self._attr_unique_id = f"{entry.entry_id}_{description.key}"
        self._attr_translation_key = description.translation_key
        self._attr_icon = description.icon
        if description.device_class:
            self._attr_device_class = description.device_class
        if description.state_class:
            self._attr_state_class = description.state_class
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name=entry.title,
            manufacturer=MANUFACTURER,
            model="Land-based fishing forecast",
        )

    @property
    def available(self) -> bool:
        # Keep showing the last good forecast through a failed refresh; the
        # windows in it still expire on schedule (see coordinator).
        return self.coordinator.view is not None

    @property
    def native_value(self) -> Any:
        view = self.coordinator.view
        if view is None:
            return None
        return self._description.value_fn(view)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        view = self.coordinator.view
        if view is None:
            return {}
        attrs = self._description.attr_fn(view)
        # The card uses this to call the fishing_forecast/hourly websocket command.
        attrs["entry_id"] = self._entry_id
        if self._description.key == "best_day":
            coord = self.coordinator
            attrs["update_ok"] = coord.last_update_success
            attrs["update_error"] = (
                None
                if coord.last_update_success or coord.last_exception is None
                else str(coord.last_exception)
            )
            attrs["last_attempt"] = (
                coord.last_attempt_utc.isoformat() if coord.last_attempt_utc else None
            )
            attrs["update_interval_minutes"] = coord.update_minutes
        return attrs
