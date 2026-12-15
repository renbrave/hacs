"""Base entity and devices. A home is one device, its solar system: the
powers now, the energy today and the solar surplus. Each of its appliances is
a device of its own, connected through the home's, with its recommendation,
solar window and suggested start."""

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import SolarChainConfigEntry, SolarChainCoordinator, SolarChainHome

# (unique_id, factory) for each entity a home should have.
type EntitySpecs = Iterable[tuple[str, Callable[[], Entity]]]


def appliance_identifier(site_id: str, appliance_id: str) -> str:
    """The device identifier of a home's appliance (a site ID has no "/")."""
    return f"{site_id}/{appliance_id}"


def home_device_info(site_id: str, name: str) -> DeviceInfo:
    """The home's device: its solar system."""
    return DeviceInfo(identifiers={(DOMAIN, site_id)}, name=name, manufacturer=MANUFACTURER, model=MODEL)


def appliance_name(appliance: dict[str, Any]) -> str:
    name = appliance.get("name")
    return name if isinstance(name, str) and name.strip() else appliance["id"]


def appliance_device_info(site_id: str, appliance: dict[str, Any], home_device_id: str) -> Any:
    """An appliance's device: a child device of its home's, which the home's
    device page lists."""
    return dr.ChildDeviceInfo(
        identifiers={(DOMAIN, appliance_identifier(site_id, appliance["id"]))},
        name=appliance_name(appliance),
        parent_device_id=home_device_id,
    )


@callback
def async_update_devices(hass: HomeAssistant, entry: SolarChainConfigEntry) -> dict[str, str]:
    """Create or rename the homes' and appliances' devices, a home's before
    its appliances'; the homes' device IDs by site."""
    registry = dr.async_get(hass)
    homes: dict[str, str] = {}
    for site_id, home in (entry.runtime_data.data or {}).items():
        device = registry.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, site_id)}, name=home.name,
            manufacturer=MANUFACTURER, model=MODEL,
        )
        homes[site_id] = device.id
        for appliance in home.appliances:
            registry.async_get_or_create_child(
                config_entry_id=entry.entry_id,
                identifiers={(DOMAIN, appliance_identifier(site_id, appliance["id"]))},
                name=appliance_name(appliance),
                parent_device_id=device.id,
            )
    return homes


def entity_unique_id(site_id: str, key: str, appliance_id: str | None = None) -> str:
    """`{site_id}_{key}` for a home, `{site_id}_{appliance_id}_{key}` for an appliance."""
    return f"{site_id}_{key}" if appliance_id is None else f"{site_id}_{appliance_id}_{key}"


class SolarChainEntity(CoordinatorEntity[SolarChainCoordinator]):
    """An entity of a SolarChain home, or of one of its appliances."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SolarChainCoordinator,
        site_id: str,
        key: str,
        appliance: dict[str, Any] | None = None,
    ) -> None:
        """Attach the entity to its home's device, or its appliance's."""
        super().__init__(coordinator)
        self.site_id = site_id
        self.appliance_id: str | None = appliance["id"] if appliance else None
        self._attr_unique_id = entity_unique_id(site_id, key, self.appliance_id)
        if appliance is None:
            self._attr_device_info = home_device_info(site_id, coordinator.data[site_id].name)
        else:
            # Its home's device exists already (async_update_devices).
            home_device = dr.async_get(coordinator.hass).async_get_device_by_identifier(
                (DOMAIN, site_id), coordinator.config_entry.entry_id)
            self._attr_device_info = appliance_device_info(site_id, appliance, home_device.id)

    @property
    def home(self) -> SolarChainHome | None:
        """The home as last read, None once it stopped being listed."""
        return (self.coordinator.data or {}).get(self.site_id)

    @property
    def view(self) -> dict[str, Any] | None:
        """The home's view, None while it is refused (403)."""
        home = self.home
        return home.view if home else None

    def section(self, name: str) -> dict[str, Any] | None:
        """A section of the view (snapshot, today, sensors) when it is an object."""
        value = (self.view or {}).get(name)
        return value if isinstance(value, dict) else None

    @property
    def available(self) -> bool:
        """Unavailable when the poll failed, the home is refused or gone, or
        (appliance entities) the appliance was removed or disabled."""
        if not super().available or self.view is None:
            return False
        if self.appliance_id is None:
            return True
        return any(a["id"] == self.appliance_id for a in self.home.appliances)


def add_entities_as_they_appear(
    entry: SolarChainConfigEntry,
    add_entities: Callable[[Iterable[Entity]], None],
    specs: Callable[[SolarChainCoordinator, str, SolarChainHome], EntitySpecs],
) -> None:
    """Add a platform's entities now, and later for each home or appliance
    that shows up. Entities of one that goes away stay, unavailable."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def add_new() -> None:
        # The devices first: an appliance's is connected through its home's.
        async_update_devices(coordinator.hass, entry)
        new = []
        for site_id, home in (coordinator.data or {}).items():
            for unique_id, factory in specs(coordinator, site_id, home):
                if unique_id not in known:
                    known.add(unique_id)
                    new.append(factory())
        if new:
            add_entities(new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))
