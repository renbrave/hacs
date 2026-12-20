"""Polling for SolarChain: one coordinator per account (config entry).

Every 5 minutes it reads each home's view; the list of homes at most hourly;
a home's routines when they are older than 6 hours (and at startup). The data
is keyed by site_id.

While the owner shares the appliance list (options), each poll also works
out which of this Home Assistant's devices look like appliances (devices.py)
and sends them to the home picked when they changed or a day passed; a home
that shouldn't have the list anymore gets an empty one, which deletes it.
While the owner allows entities for SolarChain's gateway (webhook.py), the
same message carries what it may switch and how to reach the webhook
(`control`); None withdraws it.
"""

from dataclasses import dataclass
from datetime import datetime
import hashlib
import json
import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from . import control as gateway_control, devices as appliance_devices
from .api import (
    SolarChainApi,
    SolarChainApiError,
    SolarChainAuthError,
    SolarChainForbiddenError,
    SolarChainUnknownHomeError,
    has_devices_scope,
    owned_homes,
)
from .const import (
    CONF_CONTROL_ENTITIES,
    CONF_DEVICES_HOME,
    CONF_DEVICES_SHARED_WITH,
    CONF_SCOPE,
    CONF_SHARE_DEVICES,
    DEFAULT_TIMEZONE,
    DEVICES_INTERVAL,
    DOMAIN,
    ROUTINES_INTERVAL,
    SITES_INTERVAL,
    UPDATE_INTERVAL,
)

_LOGGER = logging.getLogger(__name__)

type SolarChainConfigEntry = ConfigEntry[SolarChainCoordinator]


def _dict(value: Any) -> dict[str, Any] | None:
    return value if isinstance(value, dict) else None


@dataclass(frozen=True)
class SolarChainHome:
    """One home as last read."""

    site: dict[str, Any]  # from GET home/sites
    view: dict[str, Any] | None = None  # GET home/sites/{id}; None while refused (403, or 400 unknown home)
    routines: dict[str, Any] | None = None  # GET home/sites/{id}/routines
    routines_at: datetime | None = None
    forbidden: bool = False

    @property
    def site_id(self) -> str:
        """The home's site ID."""
        return self.site["site_id"]

    def _site_field(self, field: str) -> Any:
        for source in (_dict((self.view or {}).get("site")), _dict((self.routines or {}).get("site")), self.site):
            if source and isinstance(source.get(field), str) and source[field].strip():
                return source[field]
        return None

    @property
    def name(self) -> str:
        """The home's name, else its site ID."""
        return self._site_field("name") or self.site_id

    @property
    def timezone(self) -> str:
        """The zone of the home's local days and routine times."""
        return self._site_field("timezone") or DEFAULT_TIMEZONE

    @property
    def appliances(self) -> list[dict[str, Any]]:
        """The enabled appliances, in priority order (from the view, else the
        list of homes)."""
        settings = _dict((self.view or {}).get("settings"))
        listed = settings.get("appliances") if settings else self.site.get("appliances")
        return [
            a
            for a in listed or []
            if isinstance(a, dict) and isinstance(a.get("id"), str) and a.get("enabled", True) is True
        ]


class SolarChainCoordinator(DataUpdateCoordinator[dict[str, SolarChainHome]]):
    """Reads the homes of one SolarChain account."""

    config_entry: SolarChainConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: SolarChainConfigEntry, api: SolarChainApi, control: Any = None
    ) -> None:
        """Poll every 5 minutes. `control`: the gateway's webhook (webhook.py
        ControlRuntime), None while no entity is allowed."""
        super().__init__(hass, _LOGGER, config_entry=entry, name=DOMAIN, update_interval=UPDATE_INTERVAL)
        self.api = api
        self.control = control
        self._sites: list[dict[str, Any]] = []
        self._sites_at: datetime | None = None
        # Homes whose refusal (403, or 400 unknown home) was already logged.
        self._refused: set[str] = set()
        # The appliance list: what went last (target and devices) and when,
        # how many, and whether SolarChain stopped taking it.
        self._devices_sent: str | None = None
        self._devices_sent_at: datetime | None = None
        self._devices_count: int | None = None
        self._devices_paused_until: datetime | None = None
        self._devices_refused = False
        # Appliances whose device waits to move to its other group (entity.py
        # async_update_devices), (site_id, appliance_id): moved on a reload.
        self.moving: set[tuple[str, str]] = set()
        # The entities' names in Home Assistant's entity ID language, for an
        # appliance's entity IDs (entity.py appliance_entity_id; __init__.py).
        self.object_id_names: dict[str, str] = {}

    @property
    def owned_homes(self) -> list[tuple[str, str]]:
        """(site_id, name) of the account's own homes: where the appliance list may go."""
        return owned_homes(self._sites)

    @property
    def devices_status(self) -> dict[str, Any]:
        """The appliance list's state, for diagnostics (no device names)."""
        return {
            "share": bool(self.config_entry.options.get(CONF_SHARE_DEVICES)),
            "home": self.config_entry.options.get(CONF_DEVICES_HOME),
            "scope_granted": has_devices_scope(self.config_entry.data.get(CONF_SCOPE)),
            "shared_with": self.config_entry.data.get(CONF_DEVICES_SHARED_WITH),
            "sent_at": self._devices_sent_at.isoformat() if self._devices_sent_at else None,
            "count": self._devices_count,
            "refused": self._devices_refused,
            # What the gateway may switch: how many, and whether its webhook is up (never its id).
            "control_entities": len(gateway_control.allowed_entities(
                self.config_entry.options.get(CONF_CONTROL_ENTITIES))),
            "control_webhook": self.control is not None,
            "control_via": self.control.via if self.control is not None else None,
            "control_url_known": bool(self.control and self.control.reachable()),
        }

    async def _async_update_data(self) -> dict[str, SolarChainHome]:
        now = dt_util.utcnow()
        previous = self.data or {}
        try:
            sites = await self._async_sites(now)
            homes = {}
            for site in sites:
                homes[site["site_id"]] = await self._async_home(site, previous.get(site["site_id"]), now)
        except SolarChainAuthError as err:
            raise ConfigEntryAuthFailed(f"SolarChain refused the sign-in ({err})") from err
        except SolarChainApiError as err:
            raise UpdateFailed(str(err)) from err
        await self._async_sync_devices(homes, now)
        return homes

    async def _async_sites(self, now: datetime) -> list[dict[str, Any]]:
        if self._sites_at is not None and now - self._sites_at < SITES_INTERVAL:
            return self._sites
        account = await self.api.async_get_sites()
        sites = [
            s
            for s in account.get("sites") or []
            if isinstance(s, dict) and isinstance(s.get("site_id"), str) and s["site_id"]
        ]
        listed = {s["site_id"] for s in sites}
        for site in self._sites:
            if site["site_id"] not in listed:
                _LOGGER.info(
                    "SolarChain home %s is no longer shared with Home Assistant; its entities are unavailable",
                    site["site_id"],
                )
        self._refused &= listed
        self._sites, self._sites_at = sites, now
        return sites

    async def _async_home(
        self, site: dict[str, Any], previous: SolarChainHome | None, now: datetime
    ) -> SolarChainHome:
        site_id = site["site_id"]
        try:
            view = await self.api.async_get_home(site_id)
            routines, routines_at = await self._async_routines(site_id, previous, now)
        except (SolarChainForbiddenError, SolarChainUnknownHomeError) as err:
            # One home refused leaves the others: its entities go unavailable
            # until it reads again, and the refusal is logged once.
            if site_id not in self._refused:
                self._refused.add(site_id)
                if isinstance(err, SolarChainUnknownHomeError):
                    _LOGGER.warning(
                        "SolarChain doesn't know home %s, or this account can no longer see it (400): "
                        "it may have been removed, or your access to it. Its entities are unavailable",
                        site_id,
                    )
                else:
                    _LOGGER.warning(
                        "SolarChain refused access to home %s (403): its smart home integrations may be "
                        "turned off in the SolarChain portal. Its entities are unavailable",
                        site_id,
                    )
            return SolarChainHome(site=site, forbidden=True)
        if site_id in self._refused:
            self._refused.discard(site_id)
            _LOGGER.info("SolarChain home %s is readable again", site_id)
        return SolarChainHome(site=site, view=view, routines=routines, routines_at=routines_at)

    async def _async_routines(
        self, site_id: str, previous: SolarChainHome | None, now: datetime
    ) -> tuple[dict[str, Any] | None, datetime | None]:
        """The home's routines, fetched again when older than 6 hours. A failed
        refresh keeps the ones read before (or none) and retries on the next
        poll: suggested starts aren't worth the rest of the home's entities."""
        routines = previous.routines if previous else None
        fetched_at = previous.routines_at if previous else None
        if fetched_at is not None and now - fetched_at < ROUTINES_INTERVAL:
            return routines, fetched_at
        try:
            return await self.api.async_get_routines(site_id), now
        except (SolarChainAuthError, SolarChainForbiddenError, SolarChainUnknownHomeError):
            raise
        except SolarChainApiError as err:
            _LOGGER.debug("Keeping the routines of home %s for now: %s", site_id, err)
            return routines, fetched_at

    # ─── The appliance list (plan 2026-10-24-001 §10) ───

    def _devices_target(self, homes: dict[str, SolarChainHome]) -> str | None:
        """The home the list (and the gateway's block) goes to: the one picked
        in the options, else the account's only own home; while it is listed
        and readable, and something is shared."""
        options = self.config_entry.options
        if not options.get(CONF_SHARE_DEVICES) and self.control is None:
            return None
        owned = [site_id for site_id, _ in self.owned_homes]
        wanted = options.get(CONF_DEVICES_HOME)
        if wanted not in owned:
            wanted = owned[0] if len(owned) == 1 else None
        home = homes.get(wanted) if wanted else None
        return wanted if home is not None and not home.forbidden else None

    async def _async_sync_devices(self, homes: dict[str, SolarChainHome], now: datetime) -> None:
        """Send the list when it changed or a day passed; withdraw it from a
        home that shouldn't have it. Never fails the poll: the entities don't
        depend on it. Only counts are logged, never the devices."""
        if self._devices_refused or not has_devices_scope(self.config_entry.data.get(CONF_SCOPE)):
            return
        if self._devices_paused_until is not None and now < self._devices_paused_until:
            return
        target = self._devices_target(homes)
        shared = self.config_entry.data.get(CONF_DEVICES_SHARED_WITH)
        if isinstance(shared, str) and shared != target:
            result = await self._async_put_devices(shared, [], None)
            if result == "failed":
                return
            if result in ("sent", "forbidden"):
                # Deleted; or that home takes nothing from this account now:
                # its integrations off deleted it, a new owner doesn't see it.
                self._set_shared_with(None)
                shared = None
        if target is None or self._devices_refused:
            return
        listed = (appliance_devices.candidates(self._registry_devices())
                  if self.config_entry.options.get(CONF_SHARE_DEVICES) else [])
        block = self.control.control_block() if self.control is not None else None
        if not listed and block is None and shared is None:
            return
        fingerprint = hashlib.sha256(
            json.dumps([target, listed, block], sort_keys=True, separators=(",", ":")).encode()
        ).hexdigest()
        if (
            fingerprint == self._devices_sent
            and self._devices_sent_at is not None
            and now - self._devices_sent_at < DEVICES_INTERVAL
        ):
            return
        result = await self._async_put_devices(target, listed, block)
        if result == "sent":
            self._devices_sent, self._devices_sent_at, self._devices_count = fingerprint, now, len(listed)
            self._set_shared_with(target if listed or block is not None else None)
            _LOGGER.debug("Sent SolarChain home %s a list of %s appliance-like devices", target, len(listed))
        elif result == "forbidden":
            self._devices_paused_until = now + SITES_INTERVAL
            _LOGGER.info(
                "SolarChain didn't take this Home Assistant's appliance list for home %s: only "
                "the home's owner can send it, while its smart home integrations are on. Trying again in an hour",
                target,
            )

    async def _async_put_devices(
        self, site_id: str, listed: list[dict[str, str]], block: dict[str, Any] | None
    ) -> str:
        """"sent", "forbidden" (403, or 400 unknown home: the home takes
        nothing from this account now), "refused" (401: not again until the
        entry reloads) or "failed" (anything else: the next poll retries)."""
        try:
            await self.api.async_put_devices(site_id, listed, block)
        except SolarChainAuthError:
            # Not the reads' sign-in failing (they just worked): the token
            # lacks the devices permission. Reads go on.
            self._devices_refused = True
            _LOGGER.warning(
                "SolarChain refused this Home Assistant's appliance list (401). Sign in again "
                "from the SolarChain integration's options to send it"
            )
            return "refused"
        except (SolarChainForbiddenError, SolarChainUnknownHomeError):
            return "forbidden"
        except SolarChainApiError as err:
            _LOGGER.debug("The appliance list for home %s didn't go: %s", site_id, err)
            return "failed"
        return "sent"

    def _set_shared_with(self, site_id: str | None) -> None:
        if self.config_entry.data.get(CONF_DEVICES_SHARED_WITH) == site_id:
            return
        data = {k: v for k, v in self.config_entry.data.items() if k != CONF_DEVICES_SHARED_WITH}
        if site_id is not None:
            data[CONF_DEVICES_SHARED_WITH] = site_id
        self.hass.config_entries.async_update_entry(self.config_entry, data=data)

    def _registry_devices(self) -> list[appliance_devices.DeviceInfo]:
        """This Home Assistant's devices and their enabled entities, as the
        classifier takes them."""
        device_registry = dr.async_get(self.hass)
        entity_registry = er.async_get(self.hass)
        found = []
        for device in device_registry.devices.values():
            entities = []
            for entity in er.async_entries_for_device(entity_registry, device.id):
                modes: Any = None
                if entity.domain == "climate" and (state := self.hass.states.get(entity.entity_id)) is not None:
                    modes = state.attributes.get("hvac_modes")
                entities.append(
                    appliance_devices.EntityInfo(
                        domain=entity.domain,
                        platform=entity.platform,
                        device_class=entity.device_class or entity.original_device_class,
                        translation_key=entity.translation_key,
                        hvac_modes=tuple(str(m) for m in modes) if isinstance(modes, (list, tuple)) else (),
                    )
                )
            integrations = {i[0] for i in device.identifiers if i and isinstance(i[0], str)}
            found.append(
                appliance_devices.DeviceInfo(
                    id=device.id,
                    name=device.name,
                    name_by_user=device.name_by_user,
                    manufacturer=device.manufacturer,
                    model=device.model or device.model_id,
                    integrations=frozenset(integrations | {e.platform for e in entities}),
                    entities=tuple(entities),
                    disabled=device.disabled_by is not None,
                    service=device.entry_type is dr.DeviceEntryType.SERVICE,
                )
            )
        return found
