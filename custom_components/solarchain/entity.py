"""Base entity and devices. A home is one device, its solar system: the
powers now, the energy today and the solar surplus. Its appliances are in two
groups, each a device of its own connected through the home's: the ones
SolarChain manages and the others. Each appliance is a child device of its
group, with its recommendation, solar window and suggested start, and, with a
linked plug, what it draws and used today (and, managed, what the management
saves it a month)."""

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import Entity
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import slugify

from .const import DOMAIN, MANUFACTURER, MODEL
from .coordinator import SolarChainConfigEntry, SolarChainCoordinator, SolarChainHome

# (unique_id, factory) for each entity a home should have.
type EntitySpecs = Iterable[tuple[str, Callable[[], Entity]]]

# The two groups of a home's appliances, by whether SolarChain manages them.
GROUP_MANAGED = "managed"
GROUP_OTHER = "other"
GROUPS = (GROUP_MANAGED, GROUP_OTHER)


def appliance_identifier(site_id: str, appliance_id: str) -> str:
    """The device identifier of a home's appliance (a site ID has no "/")."""
    return f"{site_id}/{appliance_id}"


def group_identifier(site_id: str, group: str) -> str:
    """The device identifier of one of a home's appliance groups ("#" is in
    neither a site ID nor an appliance's)."""
    return f"{site_id}#{group}"


def appliance_group(appliance: dict[str, Any]) -> str:
    """Managed by SolarChain (it switches its linked plug), or other."""
    return GROUP_MANAGED if appliance.get("managed") is True else GROUP_OTHER


def has_plug(appliance: dict[str, Any]) -> bool:
    """Switched through a linked plug, whose state SolarChain reads."""
    return appliance.get("control") == "device" and isinstance(appliance.get("device"), dict)


def home_device_info(site_id: str, name: str) -> DeviceInfo:
    """The home's device: its solar system."""
    return DeviceInfo(identifiers={(DOMAIN, site_id)}, name=name, manufacturer=MANUFACTURER, model=MODEL)


def appliance_name(appliance: dict[str, Any]) -> str:
    name = appliance.get("name")
    return name if isinstance(name, str) and name.strip() else appliance["id"]


def appliance_device_info(site_id: str, appliance: dict[str, Any], group_device_id: str) -> Any:
    """An appliance's device: a child device of its group's, which the
    group's device page lists."""
    return dr.ChildDeviceInfo(
        identifiers={(DOMAIN, appliance_identifier(site_id, appliance["id"]))},
        name=appliance_name(appliance),
        parent_device_id=group_device_id,
    )


@callback
def async_update_devices(hass: HomeAssistant, entry: SolarChainConfigEntry, move: bool) -> set[tuple[str, str]]:
    """Create or rename the homes' devices, their appliance groups' (those
    with appliances) and the appliances', each group's after its home's and
    an appliance's after its group's.

    An appliance whose device is under the other group (SolarChain started
    or stopped managing it), or under its home (integration 0.6), moves only
    with `move` (at setup, before any entity is added): Home Assistant can't
    give a child device another parent, so it is removed and created again,
    and its entities keep their entity IDs (Home Assistant restores them).
    Then a group left without appliances goes. Returns the appliances
    waiting for a move, (site_id, appliance_id): the entry is then reloaded,
    and their new entities wait for it."""
    registry = dr.async_get(hass)
    waiting: set[tuple[str, str]] = set()
    for site_id, home in (entry.runtime_data.data or {}).items():
        device = registry.async_get_or_create(
            config_entry_id=entry.entry_id, identifiers={(DOMAIN, site_id)}, name=home.name,
            manufacturer=MANUFACTURER, model=MODEL,
        )
        groups: dict[str, str] = {}
        for appliance in home.appliances:
            group = appliance_group(appliance)
            if group not in groups:
                groups[group] = registry.async_get_or_create(
                    config_entry_id=entry.entry_id,
                    identifiers={(DOMAIN, group_identifier(site_id, group))},
                    manufacturer=MANUFACTURER,
                    translation_key=f"{group}_appliances",
                    translation_placeholders={"home": home.name},
                    via_device_id=device.id,
                ).id
            identifier = (DOMAIN, appliance_identifier(site_id, appliance["id"]))
            current = registry.async_get_child_device_by_identifier(identifier, entry.entry_id)
            if current is not None and current.parent_device_id != groups[group]:
                if not move:
                    waiting.add((site_id, appliance["id"]))
                    continue
                registry.async_remove_device(current.id)
            registry.async_get_or_create_child(
                config_entry_id=entry.entry_id,
                identifiers={identifier},
                name=appliance_name(appliance),
                parent_device_id=groups[group],
            )
        if move:
            for group in GROUPS:
                if group in groups:
                    continue
                left = registry.async_get_device_by_identifier(
                    (DOMAIN, group_identifier(site_id, group)), entry.entry_id)
                if left is not None and not dr.async_entries_for_parent_device(registry, left.id):
                    registry.async_remove_device(left.id)
    return waiting


def appliances_with_entities(coordinator: SolarChainCoordinator, site_id: str,
                             home: SolarChainHome) -> list[dict[str, Any]]:
    """The home's appliances whose entities may be added now: not one
    waiting to move to its other group (its device is still under the old
    one until the entry reloads)."""
    return [a for a in home.appliances if (site_id, a["id"]) not in coordinator.moving]


def entity_unique_id(site_id: str, key: str, appliance_id: str | None = None, group: str | None = None) -> str:
    """`{site_id}_{key}` for a home, `{site_id}_{appliance_id}_{key}` for an
    appliance, `{site_id}#{group}_{key}` for an appliance group."""
    if group is not None:
        return f"{group_identifier(site_id, group)}_{key}"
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
        group: str | None = None,
    ) -> None:
        """Attach the entity to its home's device, its appliance group's or its appliance's."""
        super().__init__(coordinator)
        self.site_id = site_id
        self.appliance_id: str | None = appliance["id"] if appliance else None
        self.group_key = group
        self._attr_unique_id = entity_unique_id(site_id, key, self.appliance_id, group)
        if group is not None:
            # Made with its home's (async_update_devices).
            self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, group_identifier(site_id, group))})
        elif appliance is None:
            self._attr_device_info = home_device_info(site_id, coordinator.data[site_id].name)
        else:
            # Its group's device exists already (async_update_devices).
            group = dr.async_get(coordinator.hass).async_get_device_by_identifier(
                (DOMAIN, group_identifier(site_id, appliance_group(appliance))), coordinator.config_entry.entry_id)
            self._attr_device_info = appliance_device_info(site_id, appliance, group.id)

    @property
    def home(self) -> SolarChainHome | None:
        """The home as last read, None once it stopped being listed."""
        return (self.coordinator.data or {}).get(self.site_id)

    @property
    def view(self) -> dict[str, Any] | None:
        """The home's view, None while it is refused (403, or 400 unknown home)."""
        home = self.home
        return home.view if home else None

    @property
    def group_appliances(self) -> list[dict[str, Any]]:
        """A group's entity: the home's appliances in its group, as last read."""
        if self.group_key is None or self.home is None:
            return []
        return [a for a in self.home.appliances if appliance_group(a) == self.group_key]

    @property
    def appliance(self) -> dict[str, Any] | None:
        """The appliance as last read, None once removed or disabled (or for a home's entity)."""
        if self.appliance_id is None or self.home is None:
            return None
        return next((a for a in self.home.appliances if a["id"] == self.appliance_id), None)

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
        if self.group_key is not None:
            return bool(self.group_appliances)
        if self.appliance_id is None:
            return True
        return self.appliance is not None


def appliance_entity_id(coordinator: SolarChainCoordinator, domain: str, entity: "SolarChainEntity") -> str | None:
    """The entity ID an appliance's new entity gets: its home's name, the
    appliance's and its own (in Home Assistant's entity ID language), as
    before the groups (0.6), whatever group the appliance is in. Home
    Assistant would put the group's name in it, and keeps it once made."""
    home = (coordinator.data or {}).get(entity.site_id)
    appliance = entity.appliance
    if home is None or appliance is None or not entity.translation_key:
        return None
    name = coordinator.object_id_names.get(
        f"component.{DOMAIN}.entity.{domain}.{entity.translation_key}.name", entity.translation_key)
    return f"{domain}.{slugify(f'{home.name} {appliance_name(appliance)} {name}')}"


def add_entities_as_they_appear(
    entry: SolarChainConfigEntry,
    add_entities: Callable[[Iterable[Entity]], None],
    specs: Callable[[SolarChainCoordinator, str, SolarChainHome], EntitySpecs],
    domain: str,
) -> None:
    """Add a platform's (`domain`'s) entities now, and later for each home
    or appliance that shows up (its devices are made first: __init__.py).
    Entities of one that goes away stay, unavailable."""
    coordinator = entry.runtime_data
    known: set[str] = set()

    @callback
    def add_new() -> None:
        new = []
        for site_id, home in (coordinator.data or {}).items():
            for unique_id, factory in specs(coordinator, site_id, home):
                if unique_id not in known:
                    known.add(unique_id)
                    entity = factory()
                    if isinstance(entity, SolarChainEntity) and entity.appliance_id is not None:
                        if (entity_id := appliance_entity_id(coordinator, domain, entity)) is not None:
                            entity.entity_id = entity_id
                    new.append(entity)
        if new:
            add_entities(new)

    add_new()
    entry.async_on_unload(coordinator.async_add_listener(add_new))
