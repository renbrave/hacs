"""Binary sensors: the home's solar surplus and each appliance's solar window
(on the appliance's device), the latched triggers SolarChain recomputes
every 5 minutes."""

from functools import partial
from typing import Any

from homeassistant.components.binary_sensor import DOMAIN as BINARY_SENSOR_DOMAIN, BinarySensorEntity
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SolarChainConfigEntry, SolarChainCoordinator, SolarChainHome
from .entity import (
    EntitySpecs,
    SolarChainEntity,
    add_entities_as_they_appear,
    appliances_with_entities,
    entity_unique_id,
)

PARALLEL_UPDATES = 0


def _specs(coordinator: SolarChainCoordinator, site_id: str, home: SolarChainHome) -> EntitySpecs:
    yield (
        entity_unique_id(site_id, SolarChainSurplusBinarySensor.key),
        partial(SolarChainSurplusBinarySensor, coordinator, site_id),
    )
    for appliance in appliances_with_entities(coordinator, site_id, home):
        yield (
            entity_unique_id(site_id, SolarChainSolarWindowBinarySensor.key, appliance["id"]),
            partial(SolarChainSolarWindowBinarySensor, coordinator, site_id, appliance),
        )


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SolarChainConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Add the binary sensors of every home, and of homes and appliances added later."""
    add_entities_as_they_appear(entry, async_add_entities, _specs, BINARY_SENSOR_DOMAIN)


class _TriggerSensor(SolarChainEntity, BinarySensorEntity):
    """A sensor from the view's `sensors`, which is null for a home whose
    trigger sensors aren't being computed."""

    def _state(self) -> dict[str, Any] | None:
        raise NotImplementedError

    @property
    def available(self) -> bool:
        """Unavailable while the home has no trigger sensors."""
        return super().available and self.section("sensors") is not None

    @property
    def is_on(self) -> bool | None:
        """Open (on) or closed; unknown before SolarChain first computes it."""
        state = self._state()
        return state.get("open") is True if state is not None else None


class SolarChainSurplusBinarySensor(_TriggerSensor):
    """On while the solar surplus is above the home's threshold (with
    hysteresis and at least 10 minutes between changes)."""

    key = "solar_surplus"
    _attr_translation_key = "solar_surplus"

    def __init__(self, coordinator: SolarChainCoordinator, site_id: str) -> None:
        """The home's surplus trigger."""
        super().__init__(coordinator, site_id, self.key)

    def _state(self) -> dict[str, Any] | None:
        surplus = (self.section("sensors") or {}).get("surplus")
        return surplus if isinstance(surplus, dict) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """When it last changed."""
        return {"since": (self._state() or {}).get("since")}


class SolarChainSolarWindowBinarySensor(_TriggerSensor):
    """Opens once a local day, the first time the appliance can run on solar
    surplus, for its run time; then stays closed until the next day."""

    key = "solar_window"
    _attr_translation_key = "solar_window"

    def __init__(self, coordinator: SolarChainCoordinator, site_id: str, appliance: dict[str, Any]) -> None:
        """The solar window of one appliance."""
        super().__init__(coordinator, site_id, self.key, appliance)

    def _state(self) -> dict[str, Any] | None:
        appliances = (self.section("sensors") or {}).get("appliances")
        state = appliances.get(self.appliance_id) if isinstance(appliances, dict) else None
        return state if isinstance(state, dict) else None

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """When it opened or closed, and (open) until when."""
        state = self._state() or {}
        return {"since": state.get("since"), "until": state.get("until")}
