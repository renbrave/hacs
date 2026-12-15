"""Constants for the SolarChain integration."""

from datetime import timedelta
from typing import Final

DOMAIN: Final = "solarchain"
MANUFACTURER: Final = "SolarChain"
MODEL: Final = "Solar home"
# What SolarChain switched through the webhook, on the home's device (logbook.py).
EVENT_SWITCHED: Final = f"{DOMAIN}_switched"

CONF_API_URL: Final = "api_url"
CONF_OAUTH: Final = "oauth"
# The scope the last sign-in asked for (entry data).
CONF_SCOPE: Final = "scope"
# Options: send the appliance-like devices to SolarChain, and for which home.
CONF_SHARE_DEVICES: Final = "share_devices"
CONF_DEVICES_HOME: Final = "devices_home"
# Entry data: the home that has a list from here, to withdraw it from.
CONF_DEVICES_SHARED_WITH: Final = "devices_shared_with"
# Options: the entities SolarChain's gateway may switch (control.py), off
# while empty; entry data: the id of the local webhook it calls (webhook.py).
CONF_CONTROL_ENTITIES: Final = "control_entities"
CONF_WEBHOOK_ID: Final = "webhook_id"
# Options: how SolarChain reaches the webhook: through its gateway on the
# home's network (a local-only webhook), or over the internet through Home
# Assistant Cloud (Nabu Casa: a cloudhook to a webhook of its own). Entry
# data: that webhook's id and its cloudhook's URL, both secrets.
CONF_CONTROL_VIA: Final = "control_via"
VIA_GATEWAY: Final = "gateway"
VIA_CLOUD: Final = "cloud"
CONTROL_VIA: Final = (VIA_GATEWAY, VIA_CLOUD)
CONF_CLOUD_WEBHOOK_ID: Final = "cloud_webhook_id"
CONF_CLOUDHOOK_URL: Final = "cloudhook_url"
# SolarChain's API at its own address (the same API as its execute-api URL).
DEFAULT_API_URL: Final = "https://api.solarchain.cl/"

# The backend reads a home without a time zone as Chilean (lib/ranges.py).
DEFAULT_TIMEZONE: Final = "America/Santiago"

# Telemetry arrives in 5-minute windows and the trigger sensors are recomputed
# every 5 minutes, so polling faster brings nothing new.
UPDATE_INTERVAL: Final = timedelta(minutes=5)
# The homes an account sees change rarely (an owner turning integrations on).
SITES_INTERVAL: Final = timedelta(hours=1)
# The backend recomputes the patterns and routines at most every 6 hours.
ROUTINES_INTERVAL: Final = timedelta(hours=6)
# The appliance list goes when it changes, and again after this even if it
# didn't: SolarChain deletes a list 30 days after it last came.
DEVICES_INTERVAL: Final = timedelta(hours=24)
REQUEST_TIMEOUT_S: Final = 30

RECOMMENDATION_OPTIONS: Final = ["run_now", "wait", "not_today", "unknown"]
