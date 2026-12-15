"""Sensors: the home's powers now and energy today (its device); on each
appliance's device, its recommendation and its suggested start."""

from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import PERCENTAGE, UnitOfEnergy, UnitOfPower
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .const import RECOMMENDATION_OPTIONS
from .coordinator import SolarChainConfigEntry, SolarChainCoordinator, SolarChainHome
from .entity import EntitySpecs, SolarChainEntity, add_entities_as_they_appear, entity_unique_id
from .schedule import NextRun, next_run

PARALLEL_UPDATES = 0

RECOMMENDATION_ATTRIBUTES = ("reason", "start_at", "start_local", "start_day", "solar_share", "power_w")
ROUTINE_ATTRIBUTES = ("days", "start", "end", "expected_solar_share", "confidence")


@dataclass(frozen=True, kw_only=True)
class SolarChainSensorDescription(SensorEntityDescription):
    """A number from one section of the home view."""

    section: str  # "snapshot" (now) or "today"
    field: str
    attributes: tuple[str, ...] = ()


def _power(key: str, field: str, **kwargs: Any) -> SolarChainSensorDescription:
    return SolarChainSensorDescription(
        key=key,
        translation_key=key,
        section="snapshot",
        field=field,
        device_class=SensorDeviceClass.POWER,
        native_unit_of_measurement=UnitOfPower.WATT,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
        **kwargs,
    )


def _energy(key: str, field: str) -> SolarChainSensorDescription:
    # Daily counters: they restart at the home's local midnight.
    return SolarChainSensorDescription(
        key=key,
        translation_key=key,
        section="today",
        field=field,
        device_class=SensorDeviceClass.ENERGY,
        native_unit_of_measurement=UnitOfEnergy.KILO_WATT_HOUR,
        state_class=SensorStateClass.TOTAL_INCREASING,
        suggested_display_precision=2,
    )


HOME_SENSORS: tuple[SolarChainSensorDescription, ...] = (
    _power("pv_power", "pv_w"),
    _power("load_power", "load_w"),
    _power("grid_power", "grid_w"),  # + import, - export
    _power("battery_power", "battery_w"),  # + charge, - discharge
    _power("surplus_power", "surplus_w", attributes=("as_of", "age_s", "surplus_basis")),
    SolarChainSensorDescription(
        key="battery_soc",
        translation_key="battery_soc",
        section="snapshot",
        field="soc_pct",
        device_class=SensorDeviceClass.BATTERY,
        native_unit_of_measurement=PERCENTAGE,
        state_class=SensorStateClass.MEASUREMENT,
        suggested_display_precision=0,
    ),
    _energy("today_pv_energy", "pv_kwh"),
    _energy("today_load_energy", "load_kwh"),
    _energy("today_grid_import", "grid_import_kwh"),
    _energy("today_grid_export", "grid_export_kwh"),
)


def _number(value: Any) -> float | int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    return value


def _specs(coordinator: SolarChainCoordinator, site_id: str, home: SolarChainHome) -> EntitySpecs:
    for description in HOME_SENSORS:
        yield (
            entity_unique_id(site_id, description.key),
            partial(SolarChainHomeSensor, coordinator, site_id, description),
        )
    for appliance in home.appliances:
        for cls in (SolarChainRecommendationSensor, SolarChainSuggestedStartSensor):
            yield (
                entity_unique_id(site_id, cls.key, appliance["id"]),
                partial(cls, coordinator, site_id, appliance),
            )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolarChainConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the sensors of every home, and of homes and appliances added later."""
    add_entities_as_they_appear(entry, async_add_entities, _specs)


class SolarChainHomeSensor(SolarChainEntity, SensorEntity):
    """A power now (snapshot) or an energy today."""

    entity_description: SolarChainSensorDescription
    _unrecorded_attributes = frozenset({"as_of", "age_s"})

    def __init__(
        self, coordinator: SolarChainCoordinator, site_id: str, description: SolarChainSensorDescription
    ) -> None:
        """One number of the home view."""
        super().__init__(coordinator, site_id, description.key)
        self.entity_description = description

    @property
    def available(self) -> bool:
        """Powers are unavailable without a snapshot or while it is stale."""
        if not super().available:
            return False
        if self.entity_description.section != "snapshot":
            return True
        snapshot = self.section("snapshot")
        return snapshot is not None and snapshot.get("stale") is not True

    @property
    def native_value(self) -> float | int | None:
        """The number, None (unknown) when the home doesn't report it."""
        section = self.section(self.entity_description.section)
        return _number(section.get(self.entity_description.field)) if section else None

    @property
    def extra_state_attributes(self) -> dict[str, Any] | None:
        """Surplus: when it was measured and how (measured, derived, estimated)."""
        if not self.entity_description.attributes:
            return None
        section = self.section(self.entity_description.section) or {}
        return {name: section.get(name) for name in self.entity_description.attributes}


class SolarChainRecommendationSensor(SolarChainEntity, SensorEntity):
    """What to do with an appliance now: run_now, wait, not_today or unknown."""

    key = "recommendation"
    _attr_translation_key = "recommendation"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = RECOMMENDATION_OPTIONS

    def __init__(self, coordinator: SolarChainCoordinator, site_id: str, appliance: dict[str, Any]) -> None:
        """The recommendation for one appliance."""
        super().__init__(coordinator, site_id, self.key, appliance)

    def _recommendation(self) -> dict[str, Any] | None:
        for rec in (self.view or {}).get("recommendations") or []:
            if isinstance(rec, dict) and rec.get("appliance_id") == self.appliance_id:
                return rec
        return None

    @property
    def native_value(self) -> str | None:
        """The action; an action this version doesn't know reads as unknown."""
        action = (self._recommendation() or {}).get("action")
        return action if action in RECOMMENDATION_OPTIONS else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Why, when to start (if waiting) and how much of it the sun covers."""
        rec = self._recommendation() or {}
        return {name: rec.get(name) for name in RECOMMENDATION_ATTRIBUTES}


class SolarChainSuggestedStartSensor(SolarChainEntity, SensorEntity):
    """The next start of the appliance's suggested routine, worked out on the
    home's wall clock (its time zone, not Home Assistant's)."""

    key = "suggested_start"
    _attr_translation_key = "suggested_start"
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(self, coordinator: SolarChainCoordinator, site_id: str, appliance: dict[str, Any]) -> None:
        """The suggested start of one appliance."""
        super().__init__(coordinator, site_id, self.key, appliance)

    def _next(self) -> NextRun | None:
        home = self.home
        if home is None or not home.routines:
            return None
        return next_run(home.routines.get("routines"), self.appliance_id, dt_util.utcnow(), home.timezone)

    @property
    def native_value(self) -> datetime | None:
        """The next start (recomputed on every poll), None without a routine."""
        run = self._next()
        return run.start if run else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The routine behind it: day type, local start and end, solar share, confidence."""
        run = self._next()
        routine = run.routine if run else {}
        return {name: routine.get(name) for name in ROUTINE_ATTRIBUTES}
