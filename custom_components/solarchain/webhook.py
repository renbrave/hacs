"""The webhook SolarChain calls to read and switch the entities the owner
allowed (control.py; plan
docs/plans/2026-11-12-001-feature-home-assistant-local-control-plan.md),
one of two ways (the options' `control_via`):
- `gateway` (the default): SolarChain's gateway calls it on the home's
  network; Home Assistant answers only local requests (`local_only`).
- `cloud`: SolarChain calls it over the internet through Home Assistant
  Cloud (Nabu Casa), at a cloudhook made for a webhook of its own (another
  id, so the one the network knows never leaves it). Home Assistant Cloud
  must be signed in with a subscription; the cloudhook is made once it is
  connected, and deleted when the owner goes back to the gateway or
  removes the integration.

POST /api/webhook/<id>, JSON:
  {"action": "states"}                          -> {"entities": [...]}
  {"action": "set", "entity_id": ..., "on": ...} -> {"entity": {...}}

The id (or the cloudhook's URL) is a random secret that SolarChain gets
with the appliance list; it reaches the allowed entities and nothing else: an entity
outside the allowlist answers 403. The webhook exists while the owner
allows at least one entity.

Each climate device's and water heater's last running mode is remembered
from its own state changes (a Store, so a restart keeps it): "on" goes back
to it.
"""

from collections.abc import Callable
import logging
from typing import Any

from aiohttp import web

from homeassistant.components import webhook
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import ATTR_DEVICE_ID
from homeassistant.core import Context, Event, EventStateChangedData, HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.event import async_track_state_change_event
from homeassistant.helpers.network import NoURLAvailableError, get_url
from homeassistant.helpers.storage import Store

from . import control
from .const import (
    CONF_CLOUD_WEBHOOK_ID,
    CONF_CLOUDHOOK_URL,
    CONF_CONTROL_ENTITIES,
    CONF_CONTROL_VIA,
    CONF_DEVICES_HOME,
    CONF_WEBHOOK_ID,
    CONTROL_VIA,
    DOMAIN,
    EVENT_SWITCHED,
    VIA_CLOUD,
    VIA_GATEWAY,
)

_LOGGER = logging.getLogger(__name__)

STORE_VERSION = 1


def _cloud() -> Any:
    """Home Assistant Cloud's component, imported when needed (it pulls in
    much of Home Assistant), or None where it can't load."""
    try:
        from homeassistant.components import cloud  # noqa: PLC0415
    except ImportError:
        return None
    return cloud
SAVE_DELAY_S = 30


class ControlRuntime:
    """The webhook of one config entry while it allows entities."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry, allowed: list[str], via: str = VIA_GATEWAY) -> None:
        self.hass = hass
        self.entry = entry
        self.allowed = allowed
        self.via = via
        self.webhook_id: str = entry.data[CONF_CLOUD_WEBHOOK_ID if via == VIA_CLOUD else CONF_WEBHOOK_ID]
        self._listeners: list[Callable[[], None]] = []
        self._store: Store[dict[str, str]] = Store(hass, STORE_VERSION, f"{DOMAIN}.{entry.entry_id}.modes")
        self._modes: dict[str, str] = {}
        self._unsubscribe: Callable[[], None] | None = None

    async def async_start(self) -> None:
        stored = await self._store.async_load()
        self._modes = {k: v for k, v in (stored or {}).items() if k in self.allowed and isinstance(v, str)}
        # What runs now counts as the last mode too.
        for entity in self.entity_states():
            if (mode := control.running_mode(entity)) is not None:
                self._modes[entity.entity_id] = mode
        moded = [e for e in self.allowed if e.split(".", 1)[0] in ("climate", "water_heater")]
        if moded:
            self._unsubscribe = async_track_state_change_event(self.hass, moded, self._on_state_change)
        cloud_way = self.via == VIA_CLOUD
        webhook.async_register(
            self.hass, DOMAIN, "SolarChain (Home Assistant Cloud)" if cloud_way else "SolarChain gateway",
            self.webhook_id, self._async_handle, local_only=not cloud_way, allowed_methods=("POST",),
        )
        if cloud_way and (hc := _cloud()) is not None:
            self._listeners.append(hc.async_listen_connection_change(self.hass, self._on_cloud_state))
            self._listeners.append(hc.async_listen_cloudhook_change(self.hass, self.webhook_id, self._on_cloudhook))
            await self._async_cloudhook()

    async def _async_cloudhook(self) -> None:
        """The cloudhook, made (or found) once Home Assistant Cloud is
        connected with a subscription; its URL kept in the entry's data."""
        hc = _cloud()
        if hc is None or not (hc.async_active_subscription(self.hass) and hc.async_is_connected(self.hass)):
            return
        try:
            url = await hc.async_get_or_create_cloudhook(self.hass, self.webhook_id)
        except hc.CloudNotAvailable:
            return
        self._keep_url(url)

    async def _on_cloud_state(self, state: Any) -> None:
        if getattr(state, "name", None) == "CLOUD_CONNECTED" and not self.cloudhook_url:
            await self._async_cloudhook()

    @callback
    def _on_cloudhook(self, hook: dict[str, Any] | None) -> None:
        self._keep_url(hook.get("cloudhook_url") if hook else None)

    @callback
    def _keep_url(self, url: str | None) -> None:
        if self.entry.data.get(CONF_CLOUDHOOK_URL) == url:
            return
        data = {k: v for k, v in self.entry.data.items() if k != CONF_CLOUDHOOK_URL}
        if url:
            data[CONF_CLOUDHOOK_URL] = url
        self.hass.config_entries.async_update_entry(self.entry, data=data)

    @property
    def cloudhook_url(self) -> str | None:
        url = self.entry.data.get(CONF_CLOUDHOOK_URL)
        return url if isinstance(url, str) and url else None

    def reachable(self) -> bool:
        """SolarChain has an address for it: the cloudhook, or the local URL."""
        return bool(self.cloudhook_url if self.via == VIA_CLOUD else self.local_url())

    async def async_stop(self) -> None:
        webhook.async_unregister(self.hass, self.webhook_id)
        for unsubscribe in self._listeners:
            unsubscribe()
        self._listeners.clear()
        if self._unsubscribe is not None:
            self._unsubscribe()
            self._unsubscribe = None
        await self._store.async_save(self._modes)

    @callback
    def _on_state_change(self, event: Event[EventStateChangedData]) -> None:
        new = event.data["new_state"]
        if new is None:
            return
        mode = control.running_mode(control.EntityState(new.entity_id, new.state, new.attributes))
        if mode is not None and self._modes.get(new.entity_id) != mode:
            self._modes[new.entity_id] = mode
            self._store.async_delay_save(lambda: dict(self._modes), SAVE_DELAY_S)

    def entity_states(self) -> list[control.EntityState]:
        """The allowed entities as they are now (one Home Assistant knows of)."""
        registry = er.async_get(self.hass)
        out = []
        for entity_id in self.allowed:
            state = self.hass.states.get(entity_id)
            if state is None:
                continue
            power, metered = self._power(registry, entity_id)
            out.append(control.EntityState(
                entity_id, state.state, state.attributes,
                name=state.name, power_w=power, metered=metered,
            ))
        return out

    def _power(self, registry: er.EntityRegistry, entity_id: str) -> tuple[float | None, bool]:
        """What the entity's device draws, from a power sensor of the same device."""
        entry = registry.async_get(entity_id)
        if entry is None or entry.device_id is None:
            return None, False
        for other in er.async_entries_for_device(registry, entry.device_id):
            if other.domain != "sensor" or (other.device_class or other.original_device_class) != "power":
                continue
            state = self.hass.states.get(other.entity_id)
            if state is None:
                return None, True
            return control.power_w(state.state, state.attributes.get("unit_of_measurement")), True
        return None, False

    def _switched(self, entity: control.EntityState, on: bool) -> dict[str, Any]:
        """The Activity line's data: the entity, on or off, and the home's
        device it belongs on (the home the device list is for, else the only
        one)."""
        data: dict[str, Any] = {"entity_id": entity.entity_id, "name": entity.name or entity.entity_id, "on": on}
        site_id = self.entry.options.get(CONF_DEVICES_HOME)
        homes = getattr(getattr(self.entry, "runtime_data", None), "data", None) or {}
        if site_id is None and len(homes) == 1:
            site_id = next(iter(homes))
        if isinstance(site_id, str):
            device = dr.async_get(self.hass).async_get_device_by_identifier(
                (DOMAIN, site_id), self.entry.entry_id)
            if device is not None:
                data[ATTR_DEVICE_ID] = device.id
        return data

    def local_url(self) -> str | None:
        """This Home Assistant's address on the home's network, as set in its
        network settings (None when it has none)."""
        try:
            return get_url(self.hass, allow_external=False, allow_cloud=False, prefer_external=False)
        except NoURLAvailableError:
            return None

    def control_block(self) -> dict[str, Any]:
        if self.via == VIA_CLOUD:
            return control.control_block(self.entity_states(), None, self.cloudhook_url, via=VIA_CLOUD)
        return control.control_block(self.entity_states(), self.webhook_id, self.local_url())

    async def _async_handle(self, hass: HomeAssistant, webhook_id: str, request: web.Request) -> web.Response:
        try:
            body = await request.json()
        except ValueError:
            return _error("the body must be JSON", 400)
        try:
            asked = control.parse_request(body, self.allowed)
            if asked.action == "states":
                return web.json_response({"entities": [control.view(e) for e in self.entity_states()]})
            entity = next((e for e in self.entity_states() if e.entity_id == asked.entity_id), None)
            if entity is None:
                raise control.ControlError("the entity isn't in Home Assistant now", 409)
            call = control.service_call(entity, asked.on, self._modes.get(entity.entity_id))
            if call is not None:
                # The line in the home's Activity first, so the entity's change
                # is shown as caused by it (one context).
                context = Context()
                hass.bus.async_fire(EVENT_SWITCHED, self._switched(entity, asked.on), context=context)
                await hass.services.async_call(call.domain, call.service, call.data, blocking=True,
                                               context=context)
        except control.ControlError as err:
            return _error(str(err), err.status)
        except HomeAssistantError as err:
            _LOGGER.warning("SolarChain's gateway couldn't switch %s: %s", asked.entity_id, err)
            return _error("Home Assistant couldn't switch it", 502)
        _LOGGER.debug("SolarChain's gateway switched %s %s", asked.entity_id, "on" if asked.on else "off")
        now = next((e for e in self.entity_states() if e.entity_id == asked.entity_id), entity)
        return web.json_response({"entity": control.view(now)})


def _error(message: str, status: int) -> web.Response:
    return web.json_response({"error": message}, status=status)


def cloud_ready(hass: HomeAssistant) -> bool:
    """Home Assistant Cloud is signed in with a subscription (the options' check)."""
    hc = _cloud()
    return hc is not None and "cloud" in hass.config.components and hc.async_active_subscription(hass)


def control_via(options: Any) -> str:
    """How SolarChain reaches the webhook (the gateway unless the owner chose the cloud)."""
    via = options.get(CONF_CONTROL_VIA) if hasattr(options, "get") else None
    return via if via in CONTROL_VIA else VIA_GATEWAY


async def async_drop_cloudhook(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Delete the cloudhook and forget its webhook's id (a new one next
    time): the owner went back to the gateway, allows nothing any more, or
    removed the integration."""
    hook_id = entry.data.get(CONF_CLOUD_WEBHOOK_ID)
    if not isinstance(hook_id, str):
        return
    hc = _cloud()
    if CONF_CLOUDHOOK_URL in entry.data and hc is not None and hc.async_is_logged_in(hass):
        try:
            await hc.async_delete_cloudhook(hass, hook_id)
        except (hc.CloudNotAvailable, ValueError) as err:
            _LOGGER.debug("The SolarChain cloudhook wasn't deleted: %s", err)
    hass.config_entries.async_update_entry(
        entry, data={k: v for k, v in entry.data.items() if k not in (CONF_CLOUD_WEBHOOK_ID, CONF_CLOUDHOOK_URL)})


async def async_setup_control(hass: HomeAssistant, entry: ConfigEntry) -> ControlRuntime | None:
    """The webhook, while the options allow at least one entity, the way
    they say; each way's id is made once and kept in the entry's data."""
    allowed = control.allowed_entities(entry.options.get(CONF_CONTROL_ENTITIES))
    via = control_via(entry.options)
    if not allowed or via != VIA_CLOUD:
        await async_drop_cloudhook(hass, entry)
    if not allowed:
        return None
    key = CONF_CLOUD_WEBHOOK_ID if via == VIA_CLOUD else CONF_WEBHOOK_ID
    if not isinstance(entry.data.get(key), str):
        hass.config_entries.async_update_entry(entry, data={**entry.data, key: webhook.async_generate_id()})
    runtime = ControlRuntime(hass, entry, allowed, via)
    await runtime.async_start()
    return runtime
