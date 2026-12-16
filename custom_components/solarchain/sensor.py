"""Sensors: the home's powers now and energy today (its device); on each
appliance's device, its recommendation and its suggested start, and, with a
linked plug, what it draws now and used today, and, managed by SolarChain,
what the management saves it a month (as Smart home's overview shows them)."""

from dataclasses import dataclass
from datetime import datetime
from functools import partial
from typing import Any

from homeassistant.components.sensor import (
    DOMAIN as SENSOR_DOMAIN,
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
from .entity import (
    EntitySpecs,
    SolarChainEntity,
    add_entities_as_they_appear,
    appliance_group,
    appliances_with_entities,
    entity_unique_id,
    has_plug,
    GROUP_MANAGED,
    GROUPS,
)
from .schedule import NextRun, next_run

PARALLEL_UPDATES = 0

RECOMMENDATION_ATTRIBUTES = ("reason", "start_at", "start_local", "start_day", "solar_share", "power_w")
ROUTINE_ATTRIBUTES = ("days", "start", "end", "expected_solar_share", "confidence")
# What SolarChain's savings are in: Chilean pesos (its homes are Chilean).
SAVINGS_CURRENCY = "CLP"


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
    appliances = appliances_with_entities(coordinator, site_id, home)
    # Each group's totals: what its appliances with a plug draw, and what
    # the management saves the managed ones.
    for group in GROUPS:
        members = [a for a in appliances if appliance_group(a) == group]
        group_classes: list[type[SolarChainEntity]] = []
        if any(has_plug(a) for a in members):
            group_classes.append(SolarChainGroupPowerSensor)
        if members and group == GROUP_MANAGED:
            group_classes.append(SolarChainGroupSavingsSensor)
        for group_cls in group_classes:
            yield (
                entity_unique_id(site_id, group_cls.key, group=group),
                partial(group_cls, coordinator, site_id, group),
            )
    for appliance in appliances:
        classes: list[type[SolarChainEntity]] = [SolarChainRecommendationSensor, SolarChainSuggestedStartSensor]
        if has_plug(appliance):
            classes += [SolarChainAppliancePowerSensor, SolarChainApplianceEnergySensor]
        if appliance_group(appliance) == GROUP_MANAGED:
            classes.append(SolarChainApplianceSavingsSensor)
        for cls in classes:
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
    add_entities_as_they_appear(entry, async_add_entities, _specs, SENSOR_DOMAIN)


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


class _ApplianceUseSensor(SolarChainEntity, SensorEntity):
    """From the view's `appliance_use`: an appliance with a linked plug."""

    def __init__(self, coordinator: SolarChainCoordinator, site_id: str, appliance: dict[str, Any]) -> None:
        """One appliance's use."""
        super().__init__(coordinator, site_id, self.key, appliance)

    def _use(self) -> dict[str, Any]:
        uses = (self.view or {}).get("appliance_use")
        use = uses.get(self.appliance_id) if isinstance(uses, dict) else None
        return use if isinstance(use, dict) else {}

    @property
    def available(self) -> bool:
        """Unavailable once the appliance no longer has a linked plug."""
        appliance = self.appliance
        return super().available and appliance is not None and has_plug(appliance)


class SolarChainAppliancePowerSensor(_ApplianceUseSensor):
    """What the appliance draws now: its plug's reading when the plug
    measures, else its rated power while on (`measured` false); 0 when off,
    unknown while the plug is offline."""

    key = "power"
    _attr_translation_key = "power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    @property
    def native_value(self) -> float | int | None:
        """The watts, None (unknown) while its plug says nothing."""
        return _number(self._use().get("power_w"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The plug (on, off, offline) and whether it measured the power."""
        use = self._use()
        return {"plug": use.get("state"), "measured": use.get("power_measured")}


class SolarChainApplianceEnergySensor(_ApplianceUseSensor):
    """What the appliance used today, as SolarChain counts it (the plug's
    readings, else its rated power for its time on): back to 0 at the home's
    local midnight, usable as an individual device in the Energy dashboard."""

    key = "energy_today"
    _attr_translation_key = "energy_today"
    _attr_device_class = SensorDeviceClass.ENERGY
    _attr_native_unit_of_measurement = UnitOfEnergy.KILO_WATT_HOUR
    _attr_state_class = SensorStateClass.TOTAL_INCREASING
    _attr_suggested_display_precision = 2

    @property
    def native_value(self) -> float | int | None:
        """The kWh, None (unknown) while SolarChain's count is behind."""
        return _number(self._use().get("today_kwh"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Its minutes on today and whether the plug measured them."""
        use = self._use()
        return {"run_minutes": use.get("today_min"), "measured": use.get("today_measured")}


class SolarChainApplianceSavingsSensor(SolarChainEntity, SensorEntity):
    """What SolarChain's management saves a managed appliance a month: the
    solar energy it used that the home would have exported, at the home's
    price less the injection credit (the portal's estimate). Unknown while
    SolarChain has fewer days of it than it needs."""

    key = "monthly_savings"
    _attr_translation_key = "monthly_savings"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = SAVINGS_CURRENCY
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: SolarChainCoordinator, site_id: str, appliance: dict[str, Any]) -> None:
        """The savings of one managed appliance."""
        super().__init__(coordinator, site_id, self.key, appliance)

    def _savings(self) -> tuple[dict[str, Any], dict[str, Any]]:
        home = self.home
        savings = (home.routines or {}).get("savings") if home else None
        if not isinstance(savings, dict):
            return {}, {}
        appliances = savings.get("appliances")
        mine = appliances.get(self.appliance_id) if isinstance(appliances, dict) else None
        return savings, mine if isinstance(mine, dict) else {}

    @property
    def available(self) -> bool:
        """Unavailable once SolarChain no longer manages the appliance."""
        appliance = self.appliance
        return super().available and appliance is not None and appliance_group(appliance) == GROUP_MANAGED

    @property
    def native_value(self) -> float | int | None:
        """Pesos a month, None (unknown) while still estimating."""
        return _number(self._savings()[1].get("clp_month"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """The days it is estimated with (and the fewest it needs), the solar
        kWh a month and the prices behind it."""
        savings, mine = self._savings()
        return {
            "days": mine.get("days"),
            "min_days": savings.get("min_days"),
            "solar_kwh_month": mine.get("solar_kwh_month"),
            "price_clp_kwh": savings.get("price_clp_kwh"),
            "injection_clp_kwh": savings.get("injection_clp_kwh"),
        }


def _uses(view: dict[str, Any] | None) -> dict[str, Any]:
    uses = (view or {}).get("appliance_use")
    return uses if isinstance(uses, dict) else {}


def _sum(values: list[Any]) -> float | int | None:
    """The total of the numbers, None when there is none."""
    numbers = [n for n in (_number(v) for v in values) if n is not None]
    return round(sum(numbers), 1) if numbers else None


class SolarChainGroupPowerSensor(SolarChainEntity, SensorEntity):
    """What a group's appliances with a linked plug draw now, together
    (unknown while none of their plugs says)."""

    key = "power"
    _attr_translation_key = "power"
    _attr_device_class = SensorDeviceClass.POWER
    _attr_native_unit_of_measurement = UnitOfPower.WATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: SolarChainCoordinator, site_id: str, group: str) -> None:
        """The group's power now."""
        super().__init__(coordinator, site_id, self.key, group=group)

    @property
    def native_value(self) -> float | int | None:
        """The watts."""
        uses = _uses(self.view)
        return _sum([(uses.get(a["id"]) or {}).get("power_w") for a in self.group_appliances if has_plug(a)])


class SolarChainGroupSavingsSensor(SolarChainEntity, SensorEntity):
    """What SolarChain's management saves the managed appliances a month,
    together (those it has estimated; unknown while it has none)."""

    key = "monthly_savings"
    _attr_translation_key = "monthly_savings"
    _attr_device_class = SensorDeviceClass.MONETARY
    _attr_native_unit_of_measurement = SAVINGS_CURRENCY
    _attr_suggested_display_precision = 0

    def __init__(self, coordinator: SolarChainCoordinator, site_id: str, group: str) -> None:
        """The managed group's savings."""
        super().__init__(coordinator, site_id, self.key, group=group)

    @property
    def native_value(self) -> float | int | None:
        """Pesos a month."""
        home = self.home
        savings = (home.routines or {}).get("savings") if home else None
        appliances = savings.get("appliances") if isinstance(savings, dict) else None
        if not isinstance(appliances, dict):
            return None
        total = _sum([(appliances.get(a["id"]) or {}).get("clp_month") for a in self.group_appliances])
        return int(total) if total is not None else None
