"""SolarChain's sign-in: OAuth 2.0 authorization code with PKCE, public client.

The client ID and endpoints come from the server (GET home/config) and are
kept in the config entry, so there are no application credentials: the flow
and every setup register the implementation themselves.
"""

from collections.abc import Mapping

from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import config_entry_oauth2_flow

from .const import DOMAIN


class SolarChainOAuth2Implementation(config_entry_oauth2_flow.LocalOAuth2ImplementationWithPkce):
    """PKCE with SolarChain's public Home Assistant client (no secret)."""

    @property
    def name(self) -> str:
        """Name shown if Home Assistant ever lists implementations."""
        return "SolarChain"


@callback
def async_register_implementation(
    hass: HomeAssistant, oauth: Mapping[str, str], key: str = DOMAIN
) -> SolarChainOAuth2Implementation:
    """Register (or replace) the implementation for `oauth` (authorize_url,
    token_url, client_id) under `key`, the config entry's auth_implementation."""
    implementation = SolarChainOAuth2Implementation(
        hass,
        key,
        oauth["client_id"],
        authorize_url=oauth["authorize_url"],
        token_url=oauth["token_url"],
        client_secret="",
        code_verifier_length=128,
    )
    config_entry_oauth2_flow.async_register_implementation(hass, DOMAIN, implementation)
    return implementation
