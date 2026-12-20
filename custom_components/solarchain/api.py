"""Client for SolarChain's smart home API.

Routes, after the API's base URL (https://api.solarchain.cl/ unless the owner
gives another, const.py DEFAULT_API_URL; it always ends in a slash):
  GET home/config               public: the OAuth endpoints and client ID
  GET home/sites                the homes the account sees
  GET home/sites/{id}           a home now: snapshot, today, recommendations, sensors
  GET home/sites/{id}/routines  its patterns and suggested routines
  PUT home/sites/{id}/devices   the appliance-like devices of this Home Assistant,
                                while the owner shares them, and the entities
                                SolarChain's gateway may switch, while the owner
                                allows some (solarchain/home.devices)
The only write is that list; nothing else in SolarChain changes from here.
"""

from collections.abc import Awaitable, Callable, Iterable, Mapping
from http import HTTPStatus
import logging
from typing import Any
from urllib.parse import quote

import aiohttp
from yarl import URL

from .const import REQUEST_TIMEOUT_S

_LOGGER = logging.getLogger(__name__)

type TokenProvider = Callable[[], Awaitable[str]]

OAUTH_FIELDS = ("authorize_url", "token_url", "client_id", "scope")
# The scope that lets this integration send the appliance list.
DEVICES_SCOPE = "solarchain/home.devices"
DEVICES_SOURCE = "home_assistant"


def sign_in_scope(server_scope: str, share_devices: bool) -> str:
    """What to ask for at sign-in: the scopes the server offers, but the
    devices one only when the owner shares the appliance list."""
    scopes = [s for s in server_scope.split() if share_devices or s != DEVICES_SCOPE]
    return " ".join(dict.fromkeys(scopes))


def has_devices_scope(scope: Any) -> bool:
    """Whether a sign-in asked for (and so got) the devices scope."""
    return isinstance(scope, str) and DEVICES_SCOPE in scope.split()


def owned_homes(sites: Iterable[Any]) -> list[tuple[str, str]]:
    """(site_id, name) of the homes in GET home/sites that the account owns:
    the only ones it may send the appliance list for."""
    out = []
    for site in sites or ():
        if not isinstance(site, Mapping) or site.get("is_owner") is not True:
            continue
        site_id, name = site.get("site_id"), site.get("name")
        if isinstance(site_id, str) and site_id:
            out.append((site_id, name.strip() if isinstance(name, str) and name.strip() else site_id))
    return out


class SolarChainApiError(Exception):
    """The API couldn't be reached or answered with an error."""

    def __init__(self, message: str, status: int | None = None) -> None:
        """Keep the HTTP status, when there was one."""
        super().__init__(message)
        self.status = status


class SolarChainAuthError(SolarChainApiError):
    """401: the access token was refused."""


class SolarChainForbiddenError(SolarChainApiError):
    """403: no access (the list of homes), or the account reads the home but
    may not do this: its smart home integrations are off, its plan, or the
    appliance list of a home it doesn't own."""


class SolarChainUnknownHomeError(SolarChainApiError):
    """400 `Unknown site_id`: a home the account can't see, or one that is
    gone. SolarChain answers both alike, so nobody learns which homes exist."""


# How SolarChain's 400 for such a home starts (its backend's lib/access.py UnknownSite).
UNKNOWN_HOME = "Unknown site_id"


async def _unknown_home(resp: aiohttp.ClientResponse) -> bool:
    """Whether a 400 is SolarChain's `Unknown site_id`, not a refused request."""
    try:
        body = await resp.json(content_type=None)
    except (aiohttp.ClientError, ValueError):
        return False
    error = body.get("error") if isinstance(body, dict) else None
    return isinstance(error, str) and error.startswith(UNKNOWN_HOME)


def _https(value: Any) -> URL | None:
    if not isinstance(value, str) or not value.strip():
        return None
    try:
        url = URL(value.strip())
    except ValueError:
        return None
    if url.scheme != "https" or not url.host or url.user is not None or url.password is not None:
        return None
    return url


# The languages of SolarChain's sign-in page (Cognito managed login's `lang`);
# for any other it shows English.
LOGIN_LANGUAGES = ("de", "en", "es", "fr", "id", "it", "ja", "ko", "nl", "pt-BR", "zh-CN", "zh-TW")


def login_language(language: Any) -> str | None:
    """The sign-in page's language for Home Assistant's (es-419 is es, pt is
    pt-BR, zh-Hant and zh-HK are zh-TW), or None when the page hasn't it."""
    if not isinstance(language, str) or not language.strip():
        return None
    tag = language.strip().replace("_", "-").lower()
    base = tag.split("-")[0]
    if base == "pt":
        return "pt-BR"
    if base == "zh":
        return "zh-TW" if tag in ("zh-hant", "zh-tw", "zh-hk") else "zh-CN"
    return base if base in LOGIN_LANGUAGES else None


def normalize_api_url(value: Any) -> str | None:
    """The API base URL with a trailing slash, or None unless it is a plain
    https URL (no credentials, query or fragment)."""
    url = _https(value)
    if url is None or url.query_string or url.fragment:
        return None
    text = str(url)
    return text if text.endswith("/") else f"{text}/"


def parse_oauth_config(config: Mapping[str, Any]) -> dict[str, str] | None:
    """The sign-in settings from GET home/config, or None when the server has
    no Home Assistant client (oauth is null) or sends unusable ones."""
    oauth = config.get("oauth")
    if not isinstance(oauth, Mapping):
        return None
    if not all(isinstance(oauth.get(k), str) and oauth[k].strip() for k in OAUTH_FIELDS):
        return None
    if _https(oauth["authorize_url"]) is None or _https(oauth["token_url"]) is None:
        return None
    return {k: oauth[k].strip() for k in OAUTH_FIELDS}


class SolarChainApi:
    """The routes the integration reads. Tokens are never logged."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        api_url: str,
        token_provider: TokenProvider | None = None,
    ) -> None:
        """`token_provider` returns a valid access token (Home Assistant's
        OAuth2 session refreshes it); not needed for home/config."""
        self._session = session
        self._api_url = api_url if api_url.endswith("/") else f"{api_url}/"
        self._token_provider = token_provider

    @property
    def api_url(self) -> str:
        """The base URL, ending in a slash."""
        return self._api_url

    async def async_get_config(self) -> dict[str, Any]:
        """GET home/config (public)."""
        return await self._async_get("home/config", authenticated=False)

    async def async_get_sites(self) -> dict[str, Any]:
        """GET home/sites: {"user": {"sub"}, "sites": [...]}."""
        return await self._async_get("home/sites")

    async def async_get_home(self, site_id: str) -> dict[str, Any]:
        """GET home/sites/{id}: the home view."""
        return await self._async_get(f"home/sites/{quote(site_id, safe='')}")

    async def async_get_routines(self, site_id: str) -> dict[str, Any]:
        """GET home/sites/{id}/routines: analysis, profile, insights, routines."""
        return await self._async_get(f"home/sites/{quote(site_id, safe='')}/routines")

    async def async_put_devices(
        self, site_id: str, devices: list[dict[str, str]], control: dict[str, Any] | None = None
    ) -> dict[str, Any]:
        """PUT home/sites/{id}/devices: this Home Assistant's appliance-like
        devices replace the ones sent before (an empty list deletes them),
        and `control` (control.py control_block) what the gateway may switch
        (None withdraws it)."""
        return await self._async_request(
            "PUT",
            f"home/sites/{quote(site_id, safe='')}/devices",
            body={"source": DEVICES_SOURCE, "devices": devices, "control": control},
        )

    async def _async_get(self, path: str, *, authenticated: bool = True) -> dict[str, Any]:
        return await self._async_request("GET", path, authenticated=authenticated)

    async def _async_request(
        self, method: str, path: str, *, authenticated: bool = True, body: Any = None
    ) -> dict[str, Any]:
        headers = {"Accept": "application/json"}
        if authenticated:
            if self._token_provider is None:
                raise SolarChainAuthError(f"{method} {path}: no access token")
            # Outside the try below on purpose: Home Assistant's OAuth2 helper
            # raises its own errors (reauth, transient) when a refresh fails,
            # and those must reach the coordinator unchanged.
            token = await self._token_provider()
            headers["Authorization"] = f"Bearer {token}"
        url = f"{self._api_url}{path}"
        try:
            async with self._session.request(
                method, url, headers=headers, json=body, timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT_S)
            ) as resp:
                _LOGGER.debug("%s %s: %s", method, path, resp.status)
                if resp.status == HTTPStatus.UNAUTHORIZED:
                    raise SolarChainAuthError(f"{method} {path}: HTTP 401", resp.status)
                if resp.status == HTTPStatus.FORBIDDEN:
                    raise SolarChainForbiddenError(f"{method} {path}: HTTP 403", resp.status)
                if resp.status == HTTPStatus.BAD_REQUEST and await _unknown_home(resp):
                    raise SolarChainUnknownHomeError(f"{method} {path}: HTTP 400 (unknown home)", resp.status)
                if resp.status >= 400:
                    raise SolarChainApiError(f"{method} {path}: HTTP {resp.status}", resp.status)
                data = await resp.json(content_type=None)
        except (aiohttp.ClientError, TimeoutError) as err:
            raise SolarChainApiError(f"{method} {path}: {type(err).__name__}") from err
        except ValueError as err:
            raise SolarChainApiError(f"{method} {path}: the response isn't JSON") from err
        if not isinstance(data, dict):
            raise SolarChainApiError(f"{method} {path}: unexpected response")
        return data
