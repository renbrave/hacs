"""Diagnostics: the entry (tokens and client ID redacted), what each home last
returned and the appliance list's state (no device names)."""

from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.core import HomeAssistant

from .coordinator import SolarChainConfigEntry

# `token` holds the access, refresh and ID tokens; the rest guard copies of them,
# the account's identifiers and the gateway's webhook id (a secret).
TO_REDACT = {"token", "access_token", "refresh_token", "id_token", "client_id", "sub", "unique_id", "webhook_id",
             "cloud_webhook_id", "cloudhook_url"}


async def async_get_config_entry_diagnostics(hass: HomeAssistant, entry: SolarChainConfigEntry) -> dict[str, Any]:
    """Diagnostics for one SolarChain account."""
    coordinator = entry.runtime_data
    homes = {
        site_id: {
            "forbidden": home.forbidden,
            "site": home.site,
            "view": home.view,
            "routines": home.routines,
            "routines_fetched_at": home.routines_at.isoformat() if home.routines_at else None,
        }
        for site_id, home in (coordinator.data or {}).items()
    }
    return async_redact_data(
        {
            "entry": {
                "title": entry.title,
                "unique_id": entry.unique_id,
                "version": entry.version,
                "data": dict(entry.data),
                "options": dict(entry.options),
            },
            "last_update_success": coordinator.last_update_success,
            "homes": homes,
            # The appliance list's state; never the devices themselves.
            "appliance_list": coordinator.devices_status,
        },
        TO_REDACT,
    )
