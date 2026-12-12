"""What SolarChain's gateway may switch in this Home Assistant, and how
(plan docs/plans/2026-11-12-001-feature-home-assistant-local-control-plan.md).

The owner picks the entities in the integration's options: switches, water
heaters and climate devices. The gateway, on the same network, reaches them
only through this integration's local-only webhook (webhook.py), which acts
on those entities and nothing else. Pure: no Home Assistant import, so it is
tested on its own; webhook.py reads the states and calls the services.

A climate device "on" goes back to the HVAC mode it last ran in (remembered
from its own state changes), else the first of LAST_RESORT_HVAC it offers;
"off" is its `off` mode. A water heater turns on and off itself when it
supports that, else by its operation mode the same way.
"""

from collections.abc import Iterable, Mapping
from dataclasses import dataclass
import math
import re
from typing import Any

CONTROL_DOMAINS = ("switch", "water_heater", "climate")
# What the webhook takes at most (and SolarChain's gateway reports).
MAX_ENTITIES = 30
NAME_MAX = 100
ENTITY_ID_RE = re.compile(r"^(switch|water_heater|climate)\.[a-z0-9_]{1,200}$")
# Not readings: the entity can't be read or switched now.
UNREADABLE = frozenset({"unavailable", "unknown"})
OFF = "off"
# A climate device never seen running: the first of these it offers.
LAST_RESORT_HVAC = ("heat", "heat_cool", "auto", "cool")
# Home Assistant's entity features (ClimateEntityFeature, WaterHeaterEntityFeature).
CLIMATE_TURN_OFF = 128
CLIMATE_TURN_ON = 256
WATER_HEATER_ON_OFF = 8
POWER_UNITS = {"W": 1.0, "kW": 1000.0, "MW": 1_000_000.0}


class ControlError(ValueError):
    """A webhook request this integration won't act on. `status`: the HTTP
    answer (400 malformed, 403 not an allowed entity, 409 can't do it now)."""

    def __init__(self, message: str, status: int = 400) -> None:
        super().__init__(message)
        self.status = status


@dataclass(frozen=True)
class EntityState:
    """An entity as Home Assistant has it now, for what the webhook needs."""

    entity_id: str
    state: str
    attributes: Mapping[str, Any]
    name: str | None = None
    # The power its device draws (a power sensor of the same device), in W,
    # and whether its device has one at all.
    power_w: float | None = None
    metered: bool = False

    @property
    def domain(self) -> str:
        return self.entity_id.split(".", 1)[0]


@dataclass(frozen=True)
class ServiceCall:
    domain: str
    service: str
    data: dict[str, Any]


def allowed_entities(value: Any) -> list[str]:
    """The options' entity ids, valid and in a controllable domain, without
    repeats, at most MAX_ENTITIES."""
    out: list[str] = []
    for entity_id in value if isinstance(value, (list, tuple)) else ():
        if isinstance(entity_id, str) and ENTITY_ID_RE.fullmatch(entity_id) and entity_id not in out:
            out.append(entity_id)
    return out[:MAX_ENTITIES]


def is_on(entity: EntityState) -> bool | None:
    """Whether it is on now; None when it can't be read."""
    if entity.state in UNREADABLE:
        return None
    if entity.domain == "switch":
        return entity.state == "on"
    # A water heater's state is its operation mode, a climate's its HVAC mode.
    return entity.state != OFF


def power_w(value: Any, unit: Any) -> float | None:
    """A power sensor's reading in W, or None (not a number, an unknown unit)."""
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    factor = POWER_UNITS.get(unit) if isinstance(unit, str) else None
    if factor is None or not math.isfinite(number) or number < 0:
        return None
    return round(number * factor, 1)


def view(entity: EntityState) -> dict[str, Any]:
    """What the webhook answers for an entity: its id, domain, name, whether
    it is readable now, on or off, and its device's power."""
    on = is_on(entity)
    name = entity.name if isinstance(entity.name, str) and entity.name.strip() else entity.entity_id
    return {
        "id": entity.entity_id,
        "domain": entity.domain,
        "name": name.strip()[:NAME_MAX],
        "online": on is not None,
        "on": on is True,
        "power_w": entity.power_w,
    }


def running_mode(entity: EntityState) -> str | None:
    """The mode a climate device or water heater is running in now (worth
    remembering for the next "on"), None when off or unreadable."""
    if entity.domain not in ("climate", "water_heater") or is_on(entity) is not True:
        return None
    return entity.state


def _modes(entity: EntityState) -> list[str]:
    key = "hvac_modes" if entity.domain == "climate" else "operation_list"
    raw = entity.attributes.get(key)
    return [str(m) for m in raw] if isinstance(raw, (list, tuple)) else []


def _features(entity: EntityState) -> int:
    raw = entity.attributes.get("supported_features")
    return raw if isinstance(raw, int) and not isinstance(raw, bool) else 0


def _on_mode(entity: EntityState, last_mode: str | None) -> str | None:
    """The mode "on" sets: the one it last ran in, while it still offers it,
    else (a climate device) the first of LAST_RESORT_HVAC it offers, else
    (a water heater) its first mode other than off."""
    modes = [m for m in _modes(entity) if m != OFF]
    if last_mode in modes:
        return last_mode
    if entity.domain == "climate":
        return next((m for m in LAST_RESORT_HVAC if m in modes), None)
    return modes[0] if modes else None


def service_call(entity: EntityState, on: bool, last_mode: str | None = None) -> ServiceCall | None:
    """The service that switches the entity on or off; None when it already
    is so. Raises ControlError when it can't be read or has no way to."""
    now = is_on(entity)
    if now is None:
        raise ControlError("the entity is unavailable now", 409)
    if now is on:
        return None
    target = {"entity_id": entity.entity_id}
    if entity.domain == "switch":
        return ServiceCall("switch", "turn_on" if on else "turn_off", target)
    if entity.domain == "water_heater":
        if _features(entity) & WATER_HEATER_ON_OFF:
            return ServiceCall("water_heater", "turn_on" if on else "turn_off", target)
        mode = _on_mode(entity, last_mode) if on else (OFF if OFF in _modes(entity) else None)
        if mode is None:
            raise ControlError("the water heater has no mode to turn it on or off", 409)
        return ServiceCall("water_heater", "set_operation_mode", {**target, "operation_mode": mode})
    # A climate device: back to the mode it last ran in, or off.
    if on:
        mode = _on_mode(entity, last_mode)
        if mode is None:
            if _features(entity) & CLIMATE_TURN_ON:
                return ServiceCall("climate", "turn_on", target)
            raise ControlError("the climate device has no mode to turn it on", 409)
        return ServiceCall("climate", "set_hvac_mode", {**target, "hvac_mode": mode})
    if OFF in _modes(entity):
        return ServiceCall("climate", "set_hvac_mode", {**target, "hvac_mode": OFF})
    if _features(entity) & CLIMATE_TURN_OFF:
        return ServiceCall("climate", "turn_off", target)
    raise ControlError("the climate device has no way to turn it off", 409)


@dataclass(frozen=True)
class Request:
    action: str                 # "states" or "set"
    entity_id: str | None = None
    on: bool | None = None


def parse_request(body: Any, allowed: Iterable[str]) -> Request:
    """A webhook request, checked: `{"action": "states"}`, or
    `{"action": "set", "entity_id", "on"}` for an allowed entity."""
    if not isinstance(body, Mapping):
        raise ControlError("the body must be a JSON object")
    action = body.get("action")
    if action == "states":
        return Request("states")
    if action != "set":
        raise ControlError("action must be states or set")
    entity_id, on = body.get("entity_id"), body.get("on")
    if not isinstance(entity_id, str) or not ENTITY_ID_RE.fullmatch(entity_id):
        raise ControlError("entity_id must be a switch, water heater or climate entity")
    if not isinstance(on, bool):
        raise ControlError("on must be true or false")
    if entity_id not in set(allowed):
        raise ControlError("SolarChain may not switch this entity", 403)
    return Request("set", entity_id, on)


def control_block(entities: Iterable[EntityState], webhook_id: str | None, url: str | None,
                  via: str = "gateway") -> dict[str, Any]:
    """What SolarChain gets with the appliance list (PUT home/sites/{id}/devices):
    the allowed entities (id, domain, name, whether its device measures
    power) and how to reach them (`via`): through the gateway, the webhook
    id it calls and this Home Assistant's address on the home's network;
    through Home Assistant Cloud, the cloudhook's URL (which holds its own
    id) and no webhook id. A URL is None until there is one."""
    listed = []
    for entity in entities:
        shown = view(entity)
        listed.append({"id": shown["id"], "domain": shown["domain"], "name": shown["name"],
                       "metered": entity.metered})
    if via == "cloud":
        return {"via": "cloud", "entities": listed, "webhook_id": None, "url": url}
    return {"via": "gateway", "entities": listed, "webhook_id": webhook_id, "url": url}
