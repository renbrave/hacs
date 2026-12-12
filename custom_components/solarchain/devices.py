"""Which of this Home Assistant's devices look like appliances, for the
SolarChain portal's add-appliance form (plan 2026-10-24-001 §10). Pure: no
Home Assistant import, so it is tested on its own; the coordinator reads the
device and entity registries into DeviceInfo.

A device gets the SolarChain appliance type that its integration, its
entities or its name say; else "plug" when it is a smart plug or a metered
relay (any appliance can be behind one). Lights, media players, sensors
alone and the like aren't sent. Only each device's id, name, manufacturer,
model and that type leave Home Assistant.
"""

from collections.abc import Iterable
from dataclasses import dataclass
import re
import unicodedata

# The integration's own devices (the SolarChain homes) aren't appliances.
OWN_DOMAIN = "solarchain"
# What SolarChain takes (backend/lib/hub_inventory.py).
MAX_DEVICES = 50
NAME_MAX = 100
LABEL_MAX = 64
ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,64}$")

PLUG = "plug"
# The order of the list (and what stays when it is cut at MAX_DEVICES).
TYPES = (
    "dishwasher",
    "washing_machine",
    "dryer",
    "water_heater",
    "ev_charger",
    "heat_pump",
    "pool_pump",
    "other",
    PLUG,
)

# Integrations whose devices are EV chargers (core and common custom ones).
EV_CHARGER_INTEGRATIONS = frozenset(
    {
        "wallbox",
        "tesla_wall_connector",
        "ohme",
        "peblar",
        "openevse",
        "keba",
        "v2c",
        "blue_current",
        "nrgkick",
        "easee",
        "zaptec",
        "ocpp",
        "goecharger",
        "goecharger_api2",
        "alfen_wallbox",
    }
)
# Entity translation keys that name the appliance (SmartThings: washer_job_state, ...).
TRANSLATION_PREFIXES = (("dishwasher_", "dishwasher"), ("dryer_", "dryer"), ("washer_", "washing_machine"))
# A device with any of these is a light, a screen, a robot...: never an appliance here.
NOT_APPLIANCE_DOMAINS = frozenset(
    {
        "light",
        "media_player",
        "remote",
        "vacuum",
        "lawn_mower",
        "camera",
        "lock",
        "cover",
        "alarm_control_panel",
        "siren",
        "device_tracker",
    }
)
# Something to switch or set, or a power reading: sensors alone are left out.
ACTIONABLE_DOMAINS = frozenset({"switch", "water_heater", "climate", "select", "button", "number"})
POWER_CLASSES = frozenset({"power", "energy", "current"})
COOLING_MODES = frozenset({"cool", "heat_cool"})

# Names, in the order they are tried (a dishwasher before a washer, a
# washer-dryer before a dryer, a heat pump before the pool it may heat).
KEYWORDS = (
    (
        "dishwasher",
        (
            "lavavajillas",
            "lava vajillas",
            "lavaplatos",
            "lava platos",
            "lava loucas",
            "lava louca",
            "lava loicas",
            "lava loica",
            "dishwasher",
            "dish washer",
            "geschirrspuler",
            "spulmaschine",
            "lave vaisselle",
            "lavastoviglie",
            "vaatwasser",
        ),
    ),
    (
        "washing_machine",
        (
            "lavasecadora",
            "lava secadora",
            "lavadora secadora",
            "lava y seca",
            "lava e seca",
            "lava seca",
            "washer dryer",
            "washer and dryer",
            "waschtrockner",
        ),
    ),
    (
        "dryer",
        (
            "secadora",
            "secarropas",
            "maquina de secar",
            "dryer",
            "tumble dryer",
            "trockner",
            "seche linge",
            "asciugatrice",
            "droger",
            "wasdroger",
        ),
    ),
    (
        "washing_machine",
        (
            "lavadora",
            "lavarropas",
            "lavarropa",
            "maquina de lavar",
            "lava roupa",
            "lava roupas",
            "washing machine",
            "washer",
            "waschmaschine",
            "lave linge",
            "lavatrice",
            "wasmachine",
        ),
    ),
    (
        "water_heater",
        (
            "termo",
            "termo electrico",
            "termotanque",
            "calefon",
            "calefont",
            "calentador de agua",
            "boiler",
            "water heater",
            "hot water",
            "agua caliente",
            "aquecedor de agua",
            "chauffe eau",
            "warmwasser",
            "eddi",
        ),
    ),
    (
        "ev_charger",
        (
            "ev charger",
            "evse",
            "wallbox",
            "wall connector",
            "car charger",
            "charging station",
            "cargador ev",
            "cargador auto",
            "cargador de auto",
            "cargador del auto",
            "cargador electrico",
            "cargador vehiculo",
            "cargador del vehiculo",
            "electrolinera",
            "carregador",
            "carregador veicular",
            "ladestation",
            "wallbox pulsar",
            "borne de recharge",
            "zappi",
        ),
    ),
    (
        "heat_pump",
        (
            "bomba de calor",
            "heat pump",
            "aerotermia",
            "aire acondicionado",
            "air conditioner",
            "air conditioning",
            "aircon",
            "ar condicionado",
            "climatizador",
            "split",
            "mini split",
            "minisplit",
            "warmepumpe",
            "pompe a chaleur",
            "pompa di calore",
            "warmtepomp",
        ),
    ),
    (
        "pool_pump",
        (
            "piscina",
            "pileta",
            "pool",
            "pool pump",
            "bomba piscina",
            "bomba de piscina",
            "depuradora",
            "piscine",
            "zwembad",
        ),
    ),
)
# Plugs feeding these aren't worth a solar schedule (or aren't appliances).
NOT_APPLIANCE_WORDS = (
    "luz",
    "luces",
    "lampara",
    "lamp",
    "light",
    "lights",
    "iluminacion",
    "refrigerador",
    "refrigeradora",
    "nevera",
    "heladera",
    "frigorifico",
    "fridge",
    "refrigerator",
    "freezer",
    "congelador",
    "geladeira",
    "horno",
    "oven",
    "forno",
    "microondas",
    "microwave",
    "tv",
    "television",
    "televisor",
    "televisao",
    "router",
    "modem",
    "computador",
    "computer",
    "pc",
    "nas",
    "server",
    "servidor",
)


def _normalized(text: str) -> str:
    """Lowercase words without accents, padded with spaces for whole-word
    matching: " termo electrico "."""
    decomposed = unicodedata.normalize("NFKD", text.casefold())
    plain = "".join(c for c in decomposed if not unicodedata.combining(c))
    return " " + " ".join(re.sub(r"[^a-z0-9]+", " ", plain).split()) + " "


_KEYWORDS = tuple((kind, tuple(_normalized(w) for w in words)) for kind, words in KEYWORDS)
_NOT_APPLIANCE = tuple(_normalized(w) for w in NOT_APPLIANCE_WORDS)


@dataclass(frozen=True)
class EntityInfo:
    """What the classifier needs of one of the device's enabled entities."""

    domain: str
    platform: str = ""
    device_class: str | None = None
    translation_key: str | None = None
    hvac_modes: tuple[str, ...] = ()


@dataclass(frozen=True)
class DeviceInfo:
    """What the classifier needs of one device of the device registry."""

    id: str
    name: str | None
    name_by_user: str | None = None
    manufacturer: str | None = None
    model: str | None = None
    integrations: frozenset[str] = frozenset()  # identifier domains and entity platforms
    entities: tuple[EntityInfo, ...] = ()
    disabled: bool = False
    service: bool = False  # a service (weather, sun), not a device


def _clean(value: str | None, limit: int) -> str | None:
    if not isinstance(value, str):
        return None
    text = " ".join(value.split())[:limit].strip()
    return text or None


def _named(texts: Iterable[str | None]) -> str | None:
    """The appliance type the first name with a keyword says."""
    for text in texts:
        if not isinstance(text, str) or not text.strip():
            continue
        padded = _normalized(text)
        for kind, words in _KEYWORDS:
            if any(w in padded for w in words):
                return kind
    return None


def classify(device: DeviceInfo) -> str | None:
    """The appliance type to offer `device` as, or None to leave it out."""
    if device.disabled or device.service or OWN_DOMAIN in device.integrations or not device.entities:
        return None
    domains = {e.domain for e in device.entities}
    if domains & NOT_APPLIANCE_DOMAINS:
        return None
    metered = any(e.domain == "sensor" and e.device_class in POWER_CLASSES for e in device.entities)
    if not (domains & ACTIONABLE_DOMAINS or metered):
        return None
    if device.integrations & EV_CHARGER_INTEGRATIONS:
        return "ev_charger"
    if "water_heater" in domains:
        return "water_heater"
    for entity in device.entities:
        key = entity.translation_key or ""
        for prefix, kind in TRANSLATION_PREFIXES:
            if key.startswith(prefix):
                return kind
    # The user's name for it first: it says what is behind a plug.
    if (kind := _named((device.name_by_user, device.name, device.model))) is not None:
        return kind
    if any(e.domain == "climate" and COOLING_MODES & set(e.hvac_modes) for e in device.entities):
        return "heat_pump"
    switches = [e for e in device.entities if e.domain == "switch"]
    if switches and (metered or any(e.device_class == "outlet" for e in switches)):
        names = [_normalized(t) for t in (device.name_by_user, device.name) if isinstance(t, str)]
        if not any(w in n for n in names for w in _NOT_APPLIANCE):
            return PLUG
    return None


def candidates(devices: Iterable[DeviceInfo]) -> list[dict[str, str]]:
    """The list to send: appliances first, then plugs, by name; at most
    MAX_DEVICES, each field cut to what SolarChain takes."""
    out = []
    for device in devices:
        if not isinstance(device.id, str) or not ID_RE.fullmatch(device.id):
            continue
        name = _clean(device.name_by_user, NAME_MAX) or _clean(device.name, NAME_MAX)
        if name is None or (kind := classify(device)) is None:
            continue
        item = {"id": device.id, "name": name, "type": kind}
        for key, value in (("manufacturer", device.manufacturer), ("model", device.model)):
            if (text := _clean(value, LABEL_MAX)) is not None:
                item[key] = text
        out.append(item)
    out.sort(key=lambda d: (TYPES.index(d["type"]), d["name"].casefold(), d["id"]))
    return out[:MAX_DEVICES]
