"""Config flow for SolarChain: the API URL and whether to share this Home
Assistant's appliance list, then SolarChain's sign-in page, in Home
Assistant's language when it has it (OAuth 2.0
authorization code with PKCE, redirect through My Home Assistant). The
options choose again whether to share the list, for which home, and which
switches, water heaters and climate devices SolarChain's gateway may switch
(webhook.py)."""

from collections.abc import Mapping
import logging
from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    SOURCE_REAUTH,
    ConfigEntry,
    ConfigEntryState,
    ConfigFlowResult,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers import config_entry_oauth2_flow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    BooleanSelector,
    EntitySelector,
    EntitySelectorConfig,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    SelectSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)

from .api import (
    SolarChainApi,
    SolarChainApiError,
    SolarChainAuthError,
    SolarChainForbiddenError,
    TokenProvider,
    has_devices_scope,
    login_language,
    normalize_api_url,
    owned_homes,
    parse_oauth_config,
    sign_in_scope,
)
from . import control
from .const import (
    CONF_API_URL,
    CONF_CONTROL_ENTITIES,
    CONF_CONTROL_VIA,
    CONTROL_VIA,
    VIA_CLOUD,
    CONF_DEVICES_HOME,
    CONF_OAUTH,
    CONF_SCOPE,
    CONF_SHARE_DEVICES,
    DEFAULT_API_URL,
    DOMAIN,
)
from .oauth import async_register_implementation
from .webhook import cloud_ready, control_via

_LOGGER = logging.getLogger(__name__)

USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_API_URL): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
        # Off unless the owner asks: it sends SolarChain something of theirs.
        vol.Required(CONF_SHARE_DEVICES, default=False): BooleanSelector(),
    }
)


def _home_selector(homes: list[tuple[str, str]]) -> SelectSelector:
    return SelectSelector(
        SelectSelectorConfig(
            options=[SelectOptionDict(value=site_id, label=name) for site_id, name in homes],
            mode=SelectSelectorMode.DROPDOWN,
        )
    )


class SolarChainFlowHandler(config_entry_oauth2_flow.AbstractOAuth2FlowHandler, domain=DOMAIN):
    """Link a SolarChain account."""

    DOMAIN = DOMAIN
    VERSION = 1

    def __init__(self) -> None:
        """Start with no server picked."""
        super().__init__()
        self._api_url: str | None = None
        self._oauth: dict[str, str] | None = None
        self._share = False
        self._title = "SolarChain"
        self._entry_data: dict[str, Any] = {}
        self._owned: list[tuple[str, str]] = []

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> "SolarChainOptionsFlow":
        """Share the appliance list or not."""
        return SolarChainOptionsFlow()

    @property
    def logger(self) -> logging.Logger:
        """Logger for the OAuth2 helper."""
        return _LOGGER

    @property
    def extra_authorize_data(self) -> dict[str, Any]:
        """The scopes the server offers (openid solarchain/home.read), with
        solarchain/home.devices only when the appliance list is shared, and
        the sign-in page's language: Home Assistant's, when the page has it
        (the classic page at the old address ignores it)."""
        if not self._oauth:
            return {}
        # The page always asks which account: a session left in the browser
        # (another account's, say) doesn't sign in by itself.
        data = {"scope": sign_in_scope(self._oauth["scope"], self._share), "prompt": "login"}
        if (lang := login_language(self.hass.config.language)) is not None:
            data["lang"] = lang
        return data

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for the API URL and read the server's sign-in settings."""
        if (aborted := self._abort_without_my()) is not None:
            return aborted
        errors: dict[str, str] = {}
        if user_input is not None:
            if (api_url := normalize_api_url(user_input.get(CONF_API_URL))) is None:
                errors[CONF_API_URL] = "invalid_url"
            elif (error := await self._async_load_sign_in(api_url)) is not None:
                errors["base"] = error
            else:
                self._share = user_input.get(CONF_SHARE_DEVICES) is True
                return await self._async_sign_in()
        return self.async_show_form(
            step_id="user",
            data_schema=self.add_suggested_values_to_schema(
                USER_SCHEMA, user_input or {CONF_API_URL: DEFAULT_API_URL}
            ),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The refresh token expired or was revoked, or sharing the appliance
        list needs the permission the last sign-in didn't ask for."""
        self._api_url = entry_data[CONF_API_URL]
        options = self._get_reauth_entry().options
        # Sharing the list, or letting the gateway switch entities, both send to SolarChain.
        self._share = options.get(CONF_SHARE_DEVICES) is True or bool(
            control.allowed_entities(options.get(CONF_CONTROL_ENTITIES)))
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Sign in again with the same account. Home Assistant starts this flow
        on its own, so the form shows first and any abort follows a click."""
        errors: dict[str, str] = {}
        if user_input is not None:
            if (aborted := self._abort_without_my()) is not None:
                return aborted
            # Read the settings again: the server may have a new client since.
            if (error := await self._async_load_sign_in(self._api_url)) is None:
                return await self._async_sign_in()
            errors["base"] = error
        return self.async_show_form(step_id="reauth_confirm", errors=errors)

    async def async_oauth_create_entry(self, data: dict[str, Any]) -> ConfigFlowResult:
        """Signed in: identify the account and its homes."""
        api = SolarChainApi(
            async_get_clientsession(self.hass), self._api_url, _static_token(data["token"]["access_token"])
        )
        try:
            account = await api.async_get_sites()
        except SolarChainAuthError:
            return self.async_abort(reason="oauth_unauthorized")
        except SolarChainForbiddenError:
            return self.async_abort(reason="no_access")
        except SolarChainApiError as err:
            _LOGGER.debug("Could not list the account's homes: %s", err)
            return self.async_abort(reason="cannot_connect")
        user = account.get("user") if isinstance(account.get("user"), dict) else {}
        if not isinstance(sub := user.get("sub"), str) or not sub:
            return self.async_abort(reason="cannot_connect")

        await self.async_set_unique_id(sub)
        entry_data = {
            **data,
            CONF_API_URL: self._api_url,
            CONF_OAUTH: self._oauth,
            CONF_SCOPE: sign_in_scope(self._oauth["scope"], self._share),
        }
        if self.source == SOURCE_REAUTH:
            self._abort_if_unique_id_mismatch(reason="wrong_account")
            # Updates: the home that has a list from here stays known.
            return self.async_update_reload_and_abort(self._get_reauth_entry(), data_updates=entry_data)
        self._abort_if_unique_id_configured()

        sites = [s for s in account.get("sites") or [] if isinstance(s, dict)]
        if not sites:
            return self.async_abort(reason="no_homes")
        name = sites[0].get("name") if len(sites) == 1 else None
        self._title = name if isinstance(name, str) and name.strip() else "SolarChain"
        self._entry_data = entry_data
        self._owned = owned_homes(sites)
        if self._share and len(self._owned) > 1:
            return await self.async_step_devices_home()
        home = self._owned[0][0] if self._share and len(self._owned) == 1 else None
        return self._async_create(home)

    async def async_step_devices_home(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """The account owns several homes: the one this Home Assistant is in."""
        if user_input is not None:
            return self._async_create(user_input[CONF_DEVICES_HOME])
        return self.async_show_form(
            step_id="devices_home",
            data_schema=vol.Schema({vol.Required(CONF_DEVICES_HOME): _home_selector(self._owned)}),
        )

    def _async_create(self, home: str | None) -> ConfigFlowResult:
        return self.async_create_entry(
            title=self._title,
            data=self._entry_data,
            options={CONF_SHARE_DEVICES: self._share, CONF_DEVICES_HOME: home},
        )

    def _abort_without_my(self) -> ConfigFlowResult | None:
        # SolarChain's Home Assistant client accepts only the My Home Assistant
        # redirect (https://my.home-assistant.io/redirect/oauth), which Home
        # Assistant uses only while the `my` integration is loaded.
        if "my" in self.hass.config.components:
            return None
        return self.async_abort(reason="my_required")

    async def _async_load_sign_in(self, api_url: str) -> str | None:
        """Read GET home/config; an error key, or None once it is usable."""
        api = SolarChainApi(async_get_clientsession(self.hass), api_url)
        try:
            config = await api.async_get_config()
        except SolarChainApiError as err:
            _LOGGER.debug("Could not read %shome/config: %s", api_url, err)
            return "cannot_connect"
        if (oauth := parse_oauth_config(config)) is None:
            return "not_configured"
        self._api_url, self._oauth = api_url, oauth
        return None

    async def _async_sign_in(self) -> ConfigFlowResult:
        """Register this server's implementation and go to its login page."""
        async_register_implementation(self.hass, self._oauth)
        return await self.async_step_pick_implementation()


class SolarChainOptionsFlow(OptionsFlowWithReload):
    """Share this Home Assistant's appliance list or not, for which home, and
    the entities SolarChain's gateway may switch. Saving reloads the entry,
    which sends the list and the gateway's block (or withdraws them) and
    starts or stops the gateway's webhook."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """One form: the switch, the home when the account owns several, the
        devices SolarChain may switch and how it reaches them."""
        entry = self.config_entry
        if entry.state is not ConfigEntryState.LOADED:
            return self.async_abort(reason="not_loaded")
        owned = entry.runtime_data.owned_homes
        ids = [site_id for site_id, _ in owned]
        errors: dict[str, str] = {}
        if user_input is not None:
            share = user_input.get(CONF_SHARE_DEVICES) is True
            allowed = control.allowed_entities(user_input.get(CONF_CONTROL_ENTITIES))
            via = control_via(user_input)
            home = user_input.get(CONF_DEVICES_HOME)
            if home not in ids:
                home = ids[0] if len(ids) == 1 else entry.options.get(CONF_DEVICES_HOME)
            options = {CONF_SHARE_DEVICES: share, CONF_DEVICES_HOME: home, CONF_CONTROL_ENTITIES: allowed,
                       CONF_CONTROL_VIA: via}
            if (share or allowed) and not ids:
                # Only a home's owner sends its list or lets the gateway switch
                # (the API refuses anyone else): this account owns none.
                errors["base"] = "not_owner"
            elif allowed and via == VIA_CLOUD and not cloud_ready(self.hass):
                # Over the internet needs Home Assistant Cloud, signed in with a subscription.
                errors[CONF_CONTROL_VIA] = "cloud_unavailable"
        if user_input is not None and not errors:
            if (share or allowed) and not has_devices_scope(entry.data.get(CONF_SCOPE)):
                # A permission the last sign-in didn't ask for: keep the
                # choice, then sign in again for it (the reauth reloads).
                self.hass.config_entries.async_update_entry(entry, options=options)
                entry.async_start_reauth(self.hass)
                return self.async_abort(reason="sign_in_again")
            return self.async_create_entry(data=options)
        shown = {**entry.options, **(user_input or {})}

        fields: dict[Any, Any] = {
            vol.Required(CONF_SHARE_DEVICES, default=shown.get(CONF_SHARE_DEVICES) is True): BooleanSelector()
        }
        if len(owned) > 1:
            current = entry.options.get(CONF_DEVICES_HOME)
            fields[vol.Required(CONF_DEVICES_HOME, default=current if current in ids else ids[0])] = _home_selector(
                owned
            )
        # Nothing allowed until the owner picks: the allowlist the webhook enforces.
        fields[vol.Optional(
            CONF_CONTROL_ENTITIES, default=control.allowed_entities(shown.get(CONF_CONTROL_ENTITIES))
        )] = EntitySelector(EntitySelectorConfig(domain=list(control.CONTROL_DOMAINS), multiple=True))
        fields[vol.Required(CONF_CONTROL_VIA, default=control_via(shown))] = SelectSelector(SelectSelectorConfig(
            options=list(CONTROL_VIA), mode=SelectSelectorMode.LIST, translation_key=CONF_CONTROL_VIA))
        return self.async_show_form(step_id="init", data_schema=vol.Schema(fields), errors=errors)


def _static_token(access_token: str) -> TokenProvider:
    """The token just issued, for the one call the flow makes."""

    async def provide() -> str:
        return access_token

    return provide
