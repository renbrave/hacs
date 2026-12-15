"""The home's Activity: what SolarChain switched in this Home Assistant
(webhook.py fires EVENT_SWITCHED with the home's device), in Home Assistant's
language. The entity's own Activity shows the change as caused by it."""

from collections.abc import Callable
from typing import Any

from homeassistant.components.logbook import LOGBOOK_ENTRY_MESSAGE, LOGBOOK_ENTRY_NAME
from homeassistant.core import Event, HomeAssistant, callback

from .const import DOMAIN, EVENT_SWITCHED, MANUFACTURER

# (turned on, turned off) with the entity's name.
MESSAGES = {
    "en": ("turned on {name}", "turned off {name}"),
    "es": ("encendió {name}", "apagó {name}"),
    "pt": ("ligou {name}", "desligou {name}"),
}


def switched_message(language: str, on: Any, name: Any) -> str:
    """What SolarChain did, for the logbook line that starts with its name."""
    base = (language or "en").split("-")[0].lower()
    on_text, off_text = MESSAGES.get(base, MESSAGES["en"])
    return (on_text if on is True else off_text).format(name=name if isinstance(name, str) and name else "?")


@callback
def async_describe_events(
    hass: HomeAssistant,
    async_describe_event: Callable[[str, str, Callable[[Event], dict[str, Any]]], None],
) -> None:
    """Describe SolarChain's switches."""

    @callback
    def describe(event: Event) -> dict[str, Any]:
        data = event.data
        return {
            LOGBOOK_ENTRY_NAME: MANUFACTURER,
            LOGBOOK_ENTRY_MESSAGE: switched_message(hass.config.language, data.get("on"), data.get("name")),
        }

    async_describe_event(DOMAIN, EVENT_SWITCHED, describe)
