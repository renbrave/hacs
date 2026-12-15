"""SolarChain for Home Assistant: a solar home's production, surplus and the
appliances to run with the sun. It sends SolarChain this Home Assistant's
appliance-like devices while the owner shares them, and, while the owner
allows some, lets SolarChain switch those entities through a webhook: a
local-only one its gateway calls on the home's network, or one reached
through Home Assistant Cloud (webhook.py)."""

from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_entry_oauth2_flow, device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import SolarChainApi
from .const import CONF_API_URL, CONF_OAUTH, DOMAIN
from .coordinator import SolarChainConfigEntry, SolarChainCoordinator
from .entity import appliance_identifier
from .oauth import async_register_implementation
from .webhook import async_drop_cloudhook, async_setup_control

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]


async def async_setup_entry(hass: HomeAssistant, entry: SolarChainConfigEntry) -> bool:
    """Set up one SolarChain account."""
    # The implementation lives only in memory: register it again from the
    # entry before Home Assistant looks it up.
    async_register_implementation(hass, entry.data[CONF_OAUTH], entry.data["auth_implementation"])
    implementation = await config_entry_oauth2_flow.async_get_config_entry_implementation(hass, entry)
    session = config_entry_oauth2_flow.OAuth2Session(hass, entry, implementation)

    async def access_token() -> str:
        # Refresh errors (reauth needed, transient) propagate to the coordinator.
        await session.async_ensure_token_valid()
        return session.token["access_token"]

    api = SolarChainApi(async_get_clientsession(hass), entry.data[CONF_API_URL], access_token)
    # The gateway's webhook first: the first poll sends its block.
    control = await async_setup_control(hass, entry)
    coordinator = SolarChainCoordinator(hass, entry, api, control)
    try:
        await coordinator.async_config_entry_first_refresh()
    except Exception:
        if control is not None:
            await control.async_stop()
        raise
    entry.runtime_data = coordinator
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_remove_entry(hass: HomeAssistant, entry: SolarChainConfigEntry) -> None:
    """The integration removed: its cloudhook goes too (Home Assistant Cloud keeps it otherwise)."""
    await async_drop_cloudhook(hass, entry)


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: SolarChainConfigEntry, device_entry: dr.DeviceEntry
) -> bool:
    """A home's or an appliance's device can be deleted once SolarChain no
    longer lists it (the home left the account, the appliance was removed or
    turned off); its entities were unavailable since."""
    current: set[str] = set()
    for site_id, home in (entry.runtime_data.data or {}).items():
        current.add(site_id)
        current.update(appliance_identifier(site_id, a["id"]) for a in home.appliances)
    return not any(domain == DOMAIN and ident in current for domain, ident in device_entry.identifiers)


async def async_unload_entry(hass: HomeAssistant, entry: SolarChainConfigEntry) -> bool:
    """Unload a SolarChain account (and its gateway webhook)."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded and entry.runtime_data.control is not None:
        await entry.runtime_data.control.async_stop()
    return unloaded
