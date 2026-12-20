# SolarChain for Home Assistant

A custom integration that brings a SolarChain solar home into Home Assistant:
what the panels produce and the house uses now (refreshed with each 5-minute
telemetry window), today's energy, and which appliances to run with the sun.
From four weeks of the home's own data, SolarChain suggests when each
appliance should run and keeps a once-a-day trigger per appliance, so an
automation starts the dishwasher, water heater or EV charger with the sun.

Your automations can switch the appliances, with the blueprints below or
your own. Or, from version 0.3.0, you can let the SolarChain gateway in your
home switch the switches, water heaters and climate devices you pick, so
SolarChain manages those appliances itself (see
[Let SolarChain switch devices](#let-solarchain-switch-devices)).
Besides that, the one thing it sends is this Home Assistant's appliance
list, and only if the home's owner turns that on (see
[The appliance list](#the-appliance-list)).

## Requirements

- **Home Assistant 2026.11 or later**, which installs it from its
  Marketplace, or 2026.10 with HACS (the tests run on 2026.10.2).
- **An administrator account** in Home Assistant: only administrators
  install from the Marketplace.
- **My Home Assistant.** SolarChain's sign-in sends you back to
  `https://my.home-assistant.io/redirect/oauth`, the only return address its
  Home Assistant client accepts, and Home Assistant uses that address only
  while the [My Home Assistant](https://www.home-assistant.io/integrations/my/)
  integration is loaded. It is part of `default_config:`; otherwise add `my:`
  to `configuration.yaml`. Without it the setup stops with an explanation.
  The first time, my.home-assistant.io asks for your Home Assistant's address.
- **A SolarChain account** that owns the home or receives its plant alerts.
  Accounts are by invitation.
- **The home ready in the SolarChain portal.** Under *Smart home* in the
  portal's menu, its owner configures the appliances on the *Appliances* page
  (type, power, run time, start hours, days) and turns on **Smart home
  integrations** on the *Integrations* page. Homes with it off don't appear in
  Home Assistant.

<!-- ha-marketplace:exclude-start -->
## Install

### From Home Assistant's Marketplace (2026.11 and later)

The Marketplace is built into Home Assistant (**Settings → Marketplace**).
SolarChain isn't in its catalog yet, so it is added from its link, and the
Marketplace asks for a GitHub connection the first time (a free GitHub
account; the connection reads only public information).

1. [![Open in the Marketplace](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=renbrave&repository=hacs&category=integration)
   The first time, accept the Marketplace's warning and **Connect GitHub**:
   Home Assistant shows a code; open GitHub's link, sign in, enter the code
   and authorize. Then open the link again.
2. **Add** (the repository `renbrave/hacs`), then **Install**.
3. SolarChain's setup opens by itself, with no restart (see [Set up](#set-up)).

Without the link: **Settings → Marketplace → Add from link**, `renbrave/hacs`.
New versions show in **Settings → Updates**.

### With HACS (Home Assistant 2026.10)

The same link opens HACS (or **⋮ → Custom repositories**,
`https://github.com/renbrave/hacs`, type **Integration**): **Download**,
restart Home Assistant, then add SolarChain under **Settings → Devices &
services → Add integration**.

### Without the Marketplace

In the SolarChain portal, **Smart home → Integrations → Home Assistant →
Install the integration → Without the Marketplace** gives a link valid for 15
minutes: one command for Home Assistant's **Terminal & SSH** app (it
downloads the integration, checks it and unpacks it into
`/config/custom_components/`), or the `.zip` to unpack there yourself (Samba
share or the File editor app), so you have
`/config/custom_components/solarchain/manifest.json`. Then restart Home
Assistant and add the integration. A new version is installed the same way.
<!-- ha-marketplace:exclude-end -->

## Set up

1. The setup opens once the Marketplace has installed the integration; later,
   **Settings → Devices & services → Add integration → SolarChain**.
2. The API URL comes filled in (`https://api.solarchain.cl/`). Change it
   only for another SolarChain deployment; it must be `https://`. Tick **Share
   my appliance list** if you own the home and want to pick its appliances
   from Home Assistant's devices in the portal (off unless you tick it).
3. Sign in on SolarChain's login page (`auth.solarchain.cl`, in Home
   Assistant's language) with the home owner's account: only the owner's
   can share the appliance list or let the gateway switch devices. The page
   always asks which account, even when the browser is signed in to another.
   My Home Assistant brings you back and the integration lists your homes.
   Sharing, with several homes of your own, it asks which one this Home
   Assistant is in.
4. Each home becomes a device with the entities below. The entry is named
   after the home, or "SolarChain" when the account sees several.

Home Assistant keeps the sign-in fresh by itself. When it can't (the link
expired after 90 days, or was revoked), it asks you to sign in again: open
the notification and sign in with the same SolarChain account.

## Devices and entities

Each home is a device: its solar system, with the powers now and the energy
today. Its appliances are in two groups, each a device connected through the
home's: **Managed by SolarChain** (the appliances SolarChain switches
itself) and **Other appliances**. Each appliance is a device of its own,
listed on its group's page under **Child devices**, with its recommendation,
solar window and suggested start; with a linked plug, also what it draws now
and what it used today, and, managed, what SolarChain's management saves it
a month, as the portal's Smart home page shows them. The home's **Activity**
lists what SolarChain switched in this Home Assistant ("SolarChain turned on
Termo"); the switched device's own Activity shows SolarChain as the cause.

Entity IDs follow Home Assistant's language when they are created. With
Home Assistant in English and a home named "Casa" with a "Lavavajillas":
`sensor.casa_solar_power`, `binary_sensor.casa_lavavajillas_solar_window`; in
Spanish, `sensor.casa_produccion_solar`,
`binary_sensor.casa_lavavajillas_ventana_solar`. Names are translated to
English, Spanish and Portuguese (Brazil). An appliance's entity IDs keep its
home's and its own name whatever its group (`sensor.casa_termo_power_now`).
Updating from 0.5 or 0.6 keeps every entity ID: the appliances' devices move
into their groups.

The home's device:

| Entity | Type | Unit | What it is |
|---|---|---|---|
| Solar power | sensor | W | What the panels produce now |
| Home consumption | sensor | W | What the house uses now |
| Grid power | sensor | W | + importing, − exporting |
| Battery power | sensor | W | + charging, − discharging |
| Surplus power | sensor | W | Solar power the house isn't using (a charging battery counts as surplus). While the plant holds its panels back (battery full and no feed-in: they follow the house), what they could give by the forecast less the house's use. Attributes `as_of`, `age_s`, `surplus_basis` (`measured`, `derived` from the grid meter, `estimated` from the home's base load, or `held_back`: the forecast's, the panels held back) |
| Battery level | sensor | % | Battery state of charge |
| Solar energy today, Consumption today, Grid import today, Grid export today | sensor | kWh | Daily counters, back to 0 at the home's local midnight; usable in the Energy dashboard |
| Solar surplus | binary sensor | | On when the surplus reaches 1000 W, off below half of it, at least 10 minutes between changes |

The power sensors are unavailable while the home has no fresh telemetry (no
gateway heard from in 15 minutes); today's energy stays. A value the home
doesn't measure (no battery, say) is *unknown*.

The home's page lists the two groups under **Connected devices**, and each
group's page its appliances. A group shows its totals: *Power now*, what its
appliances with a linked plug draw together, and, the managed one, *Monthly
savings*, the management's for all of them. When SolarChain starts or stops
managing an appliance (its
*Managed by SolarChain* switch in the portal), its device moves to the other
group: the integration reloads itself once to move it (Home Assistant can't
give a device another parent), and its entities keep their IDs and
settings.

Each enabled appliance's device (here *Lavavajillas*):

| Entity | Type | What it is |
|---|---|---|
| Solar window | binary sensor | The trigger: opens the first time in the day the appliance can run on solar surplus inside its start window, stays open for its run time, then stays closed until the next day. Attributes `since`, `until` |
| Recommendation | sensor (enum) | `run_now`, `wait`, `not_today` or `unknown` (no fresh data). Attributes `reason`, `start_at`, `start_local`, `start_day`, `solar_share` (part of its energy the sun covers), `power_w` |
| Suggested start | sensor (timestamp) | The next start of its suggested routine: the hour the sun covered best over the last four weeks, for weekdays and weekends apart, on the home's clock (daylight saving included). Attributes `days`, `start`, `end`, `expected_solar_share`, `confidence` |
| Power now | sensor (W) | With a linked plug: what it draws, the plug's reading when the plug measures, else its rated power while on (`measured` false); 0 when off, unknown while the plug is offline. Attributes `plug` (`on`, `off`, `offline`), `measured` |
| Energy today | sensor (kWh) | With a linked plug: what it used today as SolarChain counts it (the plug's readings, else its rated power for its time on), back to 0 at the home's local midnight; usable as an individual device in the Energy dashboard. Attributes `run_minutes`, `measured` |
| Monthly savings | sensor (CLP) | Managed by SolarChain: what the management saves it a month, the solar energy it used that the home would have exported, at the home's price less the injection credit (the portal's estimate; the battery isn't counted). Unknown until SolarChain has managed it 3 days. Refreshed every 6 hours. Attributes `days`, `min_days`, `solar_kwh_month`, `price_clp_kwh`, `injection_clp_kwh` |

Appliances added later in the portal appear on their own; removed or disabled
ones become unavailable, and their device can then be deleted from its page
(**⋮ → Delete**).

Polling: each home every 5 minutes (telemetry arrives in 5-minute windows;
the appliances' power and today's use with it), the list of homes every hour,
the suggested routines and the savings every 6 hours and at startup.

## The appliance list

So the home's owner doesn't type each appliance into the portal, Home
Assistant can send SolarChain the devices that look like appliances. In the
portal, *Add appliance* then offers them per type (*Choose from Home
Assistant*), filling in the name and type.

- **Turn it on** when you set up the integration (*Share my appliance list*)
  or later in **Settings → Devices & services → SolarChain → Configure**. An
  integration set up before version 0.2.0, or without sharing, asks you to
  sign in again the first time: sending needs the `solarchain/home.devices`
  permission, which the sign-in asks for only while you share.
- **What goes**: for each device whose integration, entities or name say it
  is a dishwasher, washing machine, dryer, water heater, EV charger, heat pump
  or air conditioner, or pool pump, and for smart plugs and metered relays
  (any appliance can be behind one): its id in Home Assistant, its name (the
  one you gave it, else the integration's), manufacturer, model and that
  type. At most 50. Not its entities, states, area or anything else. Lights,
  screens, robots, sensors alone, disabled devices and SolarChain's own are
  left out, and so are plugs named for a light, a TV, a fridge or a computer.
  A plug named for its appliance ("Enchufe lavadora") goes as that appliance.
- **When**: when the list changes and once a day, to the home you picked (or
  your only own home), while its *Smart home integrations* are on. Only a
  home's owner can send it; a home you only receive alerts for takes none.
- **Gone**: turning sharing off sends an empty list, which deletes it.
  SolarChain also deletes it when the home's *Smart home integrations* are
  turned off, and 30 days after it last came (so within a month of removing
  the integration).

## Let SolarChain switch devices

SolarChain can turn the appliances it manages on and off through Home
Assistant. It never holds a Home Assistant token: it reaches one webhook that acts only on the devices
you picked, one of two ways (**Configure → How SolarChain reaches them**):

- **Through the SolarChain gateway** (the default): the gateway installed in
  your home calls Home Assistant on your own network, and Home Assistant
  answers that webhook only from there. Nothing in the cloud can reach your
  Home Assistant.
- **Over the internet, through Home Assistant Cloud** (Nabu Casa), for a
  home without a gateway: the integration opens a webhook of its own and
  asks Home Assistant Cloud for a private address that relays to it (a
  *cloudhook*, as the mobile app uses). It needs Home Assistant Cloud signed
  in with a subscription; the address is made once the cloud is connected,
  and deleted when you go back to the gateway or remove the integration.
  **SolarChain doesn't switch through it yet**: choose the gateway.

- **Pick the devices** in **Settings → Devices & services → SolarChain →
  Configure**, *Devices SolarChain's gateway may switch*: switches (smart
  plugs, relays), water heaters and climate devices. Nothing is allowed until
  you pick; anything else stays out of reach. An integration set up without
  sharing asks you to sign in again the first time (it needs the
  `solarchain/home.devices` permission).
- **How it works**: SolarChain gets the list of those devices (id, name,
  type, whether their device measures power) and how to reach the webhook:
  through the gateway, its address on your network and its secret id, which
  SolarChain passes to your gateway (it reads the devices' state every minute
  and switches them when SolarChain decides to); through Home Assistant
  Cloud, the cloudhook's address.
- **Climate devices and water heaters** go back to the mode they last ran in
  (heating, cooling, eco…), remembered from their own changes; a climate
  device never seen running starts heating if it can, else heat/cool, auto or
  cooling. "Off" is their off mode.
- **Needs**: through the gateway, a SolarChain gateway in the same home and
  network, and Home Assistant's local address set in **Settings → System →
  Network → Local network** (for example `http://192.168.1.10:8123`);
  through the cloud, Home Assistant Cloud with a subscription.
- **Stop** by removing every device from the list (the webhook closes and
  SolarChain stops switching), or by removing the integration.

In the SolarChain portal the devices appear on *Smart home → Integrations*,
in the Home Assistant card, with what the gateway last read; an appliance
picks one there, and *Managed by SolarChain* switches it.

## Privacy and security

- **It reads, and sends one list.** The sign-in asks for `openid` and
  `solarchain/home.read`, plus `solarchain/home.devices` only while you
  share the appliance list or let the gateway switch devices. Tokens with
  these scopes reach only the integration routes of the API (`/home/...`):
  they read a home, and the one write takes the appliance list (and the
  devices the gateway may switch) of a home the account owns.
- **The webhook** acts only on the devices you picked. Through the gateway it
  answers only your local network; through Home Assistant Cloud it has its
  own id, and its cloudhook address is a secret like that id. Neither is
  shown anywhere (diagnostics hide them). Removing every device closes it.
- **Sign-in.** OAuth 2.0 authorization code with PKCE, on SolarChain's login
  page. Home Assistant is a public client: there's no client secret, and the
  integration never sees your password. The API URL and the sign-in
  endpoints must be `https://`.
- **Tokens.** Home Assistant stores them in its config entry
  (`/config/.storage/core.config_entries`) and refreshes them. The
  integration never logs them; diagnostics redact the tokens and the client ID.
- **What travels.** From SolarChain: the home's current powers, today's
  energy, recommendations, trigger sensors and routines, and its appliances'
  power, use today and savings. To SolarChain: the
  appliance list above, only while you share it. SolarChain's privacy policy
  (§14) covers it. The logs and diagnostics count the devices sent, never
  name them.
- **Revoking.** Removing the integration deletes Home Assistant's copy of the
  tokens. On SolarChain's side, the home's owner turning off *Smart home
  integrations* cuts the home off at once (and deletes the appliance list),
  and disabling the account in the portal stops its sign-in from being
  refreshed. A sign-in otherwise lasts 90 days, then Home Assistant asks for
  a new one.

## Blueprints

Three automation blueprints, in `blueprints/automation/solarchain/`. Import
them with the buttons (they open your Home Assistant through My Home
Assistant), or in **Settings → Automations & scenes → Blueprints → Import
blueprint** with these addresses:

- Run an appliance in its solar window: `https://github.com/renbrave/hacs/blob/main/blueprints/automation/solarchain/run_in_solar_window.yaml`
  ([import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Frenbrave%2Fhacs%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fsolarchain%2Frun_in_solar_window.yaml))
- Run an appliance at its suggested start: `https://github.com/renbrave/hacs/blob/main/blueprints/automation/solarchain/run_at_suggested_start.yaml`
  ([import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Frenbrave%2Fhacs%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fsolarchain%2Frun_at_suggested_start.yaml))
- Follow the solar surplus (water heater, EV charger): `https://github.com/renbrave/hacs/blob/main/blueprints/automation/solarchain/follow_solar_surplus.yaml`
  ([import](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2Frenbrave%2Fhacs%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fsolarchain%2Ffollow_solar_surplus.yaml))

- **Run in solar window**: when an appliance's *solar window* opens, turns on
  a switch, smart plug, input boolean or script, or presses a button.
  Optionally turns it off when the window closes, and notifies (for example
  your phone's `notify` entity). It fires only on a real closed → open
  change, so a restart or a reload during an open window doesn't run the
  appliance twice. One automation per appliance.
- **Run at suggested start**: starts the appliance at its *suggested start*.
  Optionally only while the home's *Solar surplus* is on.
- **Follow the solar surplus**: turns a switch on when *Surplus power* stays
  above a threshold for some minutes (default 2000 W for 5 minutes) and off
  when it stays below another (default 500 W for 10 minutes), optionally only
  inside a time window (it then also turns off when the window ends). Once
  the load runs, the surplus drops by its power, so pick the off threshold
  with that in mind: below 0 W keeps it running while the sun covers most of it.

## Example automations

As entries of `automations.yaml`. The dishwasher plug on when its solar
window opens (what the first blueprint does, written out):

```yaml
- alias: Dishwasher with the sun
  triggers:
    - trigger: state
      entity_id: binary_sensor.casa_lavavajillas_solar_window
      from: "off"
      to: "on"
  actions:
    - action: switch.turn_on
      target:
        entity_id: switch.dishwasher_plug
```

The same with the blueprint, in YAML:

```yaml
- alias: Dishwasher with the sun
  use_blueprint:
    path: solarchain/run_in_solar_window.yaml
    input:
      solar_window: binary_sensor.casa_lavavajillas_solar_window
      target_entity: switch.dishwasher_plug
      turn_off_when_closed: false
      notify_entities:
        - notify.my_phone
```

A message when the solar surplus starts:

```yaml
- alias: Solar surplus available
  triggers:
    - trigger: state
      entity_id: binary_sensor.casa_solar_surplus
      from: "off"
      to: "on"
  actions:
    - action: notify.send_message
      target:
        entity_id: notify.my_phone
      data:
        message: "Solar surplus: {{ states('sensor.casa_surplus_power') }} W"
```

The water heater at its suggested start, unless SolarChain says to wait:

```yaml
- alias: Water heater at its suggested start
  triggers:
    - trigger: time
      at: sensor.casa_termo_suggested_start
  conditions:
    - condition: not
      conditions:
        - condition: state
          entity_id: sensor.casa_termo_recommendation
          state: wait
  actions:
    - action: switch.turn_on
      target:
        entity_id: switch.water_heater
```

## Troubleshooting

- **"My Home Assistant is required"**: turn on the `my` integration
  (`default_config:` or `my:` in `configuration.yaml`) and restart.
- **SolarChain's login page shows an error about the redirect**: the sign-in
  wasn't started through My Home Assistant. Start it again from Home
  Assistant with My Home Assistant on.
- **"No homes with smart home integrations turned on"**: the home's owner turns on
  *Smart home integrations* on the portal's *Integrations* page, under *Smart
  home*. The account must own the home or receive its alerts.
- **All entities of one home unavailable, and the log says SolarChain refused
  access (403)**: *Smart home integrations* was turned off for that home. If
  the log says instead that SolarChain doesn't know the home (400), your access
  to it was removed, or the home was. They come back on their own once it's on
  again, or your access is back. A home no longer shared with the account goes
  unavailable within the hour.
- **Power sensors unavailable**: the home's gateway hasn't sent telemetry in
  15 minutes. Check it in the portal.
- **Solar surplus and solar windows unavailable**: SolarChain isn't computing
  the home's triggers (smart home integrations just turned on, or the
  5-minute job stopped). They appear within minutes.
- **Suggested start unknown**: there is no routine yet. The patterns need about
  a week of data, and an appliance the sun can't carry gets none.
- **Asked to sign in again**: sign in with the same SolarChain account; a
  different one is refused.
- **"…signed in to SolarChain with an account that doesn't own any of its
  homes"** when saving *Configure*, or the portal says Home Assistant reads
  the home with an account that isn't the owner's: the integration was set
  up with another account (an admin's, or one that only receives the home's
  alerts). It reads the home, but SolarChain takes the appliance list and
  the devices the gateway may switch only from the owner's account. Remove
  the integration (**Settings → Devices & services → SolarChain → ⋮ →
  Delete**) and add it again, signing in with the owner's account. Before
  0.6.1 the login page could sign in with the browser's last session by
  itself: open the sign-in in a private window, or clear the browser's
  cookies for `auth.solarchain.cl` first.
- **The portal offers nothing from Home Assistant**: sharing is off, the
  integration waits for a new sign-in (its notification), the account doesn't
  own the home, or no device looks like an appliance. A smart plug named for
  its appliance ("Enchufe lavadora") is offered within 5 minutes; the
  diagnostics' `appliance_list` says how many devices went and when.
- **Two SolarChain accounts in one Home Assistant that share a home**: link
  only one; the home's entities would clash.
- **Debug logs**: add to `configuration.yaml`

  ```yaml
  logger:
    logs:
      custom_components.solarchain: debug
  ```

  and download the diagnostics from the integration's menu (tokens and the
  client ID are redacted).
