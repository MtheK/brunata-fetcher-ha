# Brunata Nutzerportal (BRUdirekt) for Home Assistant

**English** | [Deutsch](https://github.com/MtheK/brunata-fetcher-ha/blob/main/README.de.md)

[![CI](https://github.com/MtheK/brunata-fetcher-ha/actions/workflows/ci.yml/badge.svg)](https://github.com/MtheK/brunata-fetcher-ha/actions/workflows/ci.yml)
[![HACS](https://img.shields.io/badge/HACS-Custom-41BDF5.svg)](https://hacs.xyz)
[![Version](https://img.shields.io/github/v/release/MtheK/brunata-fetcher-ha?label=Version)](https://github.com/MtheK/brunata-fetcher-ha/releases)
[![Home Assistant](https://img.shields.io/badge/dynamic/json?url=https%3A%2F%2Fraw.githubusercontent.com%2FMtheK%2Fbrunata-fetcher-ha%2Fmain%2Fhacs.json&query=%24.homeassistant&prefix=%E2%89%A5%20&label=Home%20Assistant&color=41BDF5)](https://www.home-assistant.io)
[![License](https://img.shields.io/github/license/MtheK/brunata-fetcher-ha?label=License)](https://github.com/MtheK/brunata-fetcher-ha/blob/main/LICENSE)

Heating, hot water and cold water from the **Brunata "Nutzerportal" in Munich**
(nutzerportal.brunata-muenchen.de, app "BRUdirekt") in Home Assistant, including
all earlier months.

![Example dashboard with the consumption per month, per room and compared to the property](https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/dashboard.png)

It is the successor of the add-on
[brunata-fetcher-ha-addon](https://github.com/MtheK/brunata-fetcher-ha-addon) and
talks directly to the data services of the portal. It needs **no browser, no add-on
and no MQTT**, and works with every type of Home Assistant installation.

Another portal, such as Cologne, Hamburg, Minol or Brunata Online? See
[Other portals and projects](#other-portals-and-projects).

> [!NOTE]
> This is an unofficial project. It is not affiliated with or supported by Brunata.
> The pictures show invented data.

## Features

- Finds out what your account offers (meters, units, extras) and lets you choose
- Consumption of the current billing period per meter, in kWh or m³ (hot water in both,
  cold water [also without hot water](#cold-water-includes-the-hot-water))
- Adds the **whole history of the portal** to the long-term statistics
  (energy dashboard) and assigns new values to the month they belong to
- Optional: last month, previous year, forecast, estimate for the current month,
  weather adjusted heating, values per room, comparison with the property and the
  national average
- Keeps the sensors tidy: a device for each meter and each room, so that rooms can
  be assigned to areas
- Or keep it simple: the [light mode](#light-mode) has a single device with nothing but
  the measured values
- Notifies you when the portal has a new month or a new meter. New rooms are added
  automatically
- **Takes over the entities of both add-ons**, including history and statistics
- Keeps the last values if the portal is down, and does not lock your account with
  repeated logins

## Supported portals

| Portal | Status |
|---|---|
| BRUNATA-METRONA **Munich** for residents: nutzerportal.brunata-muenchen.de (BRUdirekt) | supported |
| Munich for property managers: portal.brunata-muenchen.de | not supported, other accounts. Residents can enter this address, it leads to the one above |
| Any other portal with the same system | none known. Enter the address during setup, it is checked before you enter credentials |

All other known portals use different systems. There are
[other projects](#other-portals-and-projects) for most of them.

## Installation

Requires Home Assistant 2026.5 or newer.

1. Open the integration in your Home Assistant and confirm that the repository is added:

   [![Open the integration in your Home Assistant](https://my.home-assistant.io/badges/hacs_repository.svg)](https://my.home-assistant.io/redirect/hacs_repository/?owner=MtheK&repository=brunata-fetcher-ha&category=integration)

   If Home Assistant asks for a connection to GitHub first, connect it and click the
   button again.

   Or add `https://github.com/MtheK/brunata-fetcher-ha` with the type *Integration*
   yourself:
   - Home Assistant 2026.11 or newer: *Settings → Marketplace → Add from link*
   - Older versions: HACS → ⋮ → *Custom repositories*
2. Download **Brunata Nutzerportal (BRUdirekt)**. A restart is only needed if Home
   Assistant asks for it in *Settings → Repairs*, for example after an update
3. *Settings → Devices & services → Add integration →* **Brunata Nutzerportal**

After signing in, the setup shows what it has found in your account:

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/setup.png" width="420" alt="Setup dialog with the values found in the portal and the sensors to choose from">

## Coming from an add-on

Both add-ons are recognized: the original
[MtheK/brunata-fetcher-ha-addon](https://github.com/MtheK/brunata-fetcher-ha-addon) and
[ChristophHornung/brunata-fetcher-ha-addon](https://github.com/ChristophHornung/brunata-fetcher-ha-addon),
which is based on it.

1. Create a backup.
2. Install the integration, but do not uninstall the add-on yet.
3. Add the integration. It finds the entities of the add-on and shows their
   values next to the ones of the portal.
4. Leave *Stop the add-on and disable its start on boot* on and confirm. If there is
   no such switch, the add-on is stopped already or runs on another system. In that
   case stop it there in *Settings → Apps* (the current name of add-ons in Home
   Assistant) and disable *Start on boot*.
5. If everything looks fine, uninstall the add-on. If nothing else uses it, you
   can also remove Mosquitto.

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/takeover.png" width="420" alt="Dialog that lists the entities of the add-on with their old and new values">

The new sensors get the **same entity ids**. Dashboards, automations, history and
statistics continue. The list in the dialog marks entities with ✗ that will be
removed, for example because you did not select the matching sensor.

*Adjust existing statistics* replaces the statistics of the add-on by the values
of the portal and adds the months before the add-on. Without it, existing statistics
are not touched and no history is added to them. You can also enable it later.

You do not have to decide immediately: disable *Continue the entities of the
add-on* to run both side by side and compare.

### What changes

| | This integration | Add-on by MtheK (0.2) | Add-on by C. Hornung (0.4.2) |
|---|---|---|---|
| Reads the portal with | direct requests | a browser in the container | direct requests |
| Works with | every type of installation | only with the Supervisor, e.g. Home Assistant OS | only with the Supervisor, e.g. Home Assistant OS |
| Also needs | – | MQTT broker | MQTT broker |
| Size on disk | 0.2 MB | 2 GB | 0.25 GB |
| Earlier months | yes | – | yes |
| Rooms, weather adjustment, estimate, comparison | yes | – | yes |

The sizes of the add-ons are those of the unpacked images, without the MQTT broker.

The integration covers what both add-ons offer. A few things are different from
Christoph Hornung's add-on on purpose:

- Its totals include an **estimate for the running month**. Here the totals contain
  only published months, and the estimate is a sensor of its own. So the values are
  lower after the change. The statistics are continued without counting anything
  twice: the estimate is taken back once.
- It spreads the history over the days of a month. Here each month is on its last
  hour, unless you enable *Spread the consumption of a month over its days*.
- The comparison of cold water for a single month shows the last published month.
- There is no sensor for the time of the next query. If the portal cannot be read for
  a while, a message in *Settings → Repairs* replaces the problem sensor.

### Coming from another integration

There is no assistant for the [other integrations for Munich](#munich), and you
hardly need one: this integration reads all months the portal still has. Select the
new sensors in the energy dashboard and in your cards. Or remove the other integration
first and rename the new entities to the old ids.

## Entities

The flat is a device with the date of the data and the buttons. Heating, hot water, cold
water and each room are devices of their own below it. The area you assigned to a room
in the add-on is kept.

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/devices.png" width="600" alt="Devices of the integration: the flat, heating, hot water, cold water and three rooms">

### Light mode

If you only want the measured values, enable *Light mode* during the setup or later in
the settings of the integration. Then there is only the device of the flat with the
consumption of the meters you selected, the date of the data, the last update and the
buttons:

| | Normal mode | Light mode |
|---|---|---|
| Devices | the flat, each meter, each room | the flat |
| Consumption of each meter, energy dashboard, history, notification | yes | yes |
| Weather adjusted heating, additional sensors, rooms | if selected | – |

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/light.png" width="500" alt="The single device in light mode with cold water, heating and hot water">

You can switch at any time. The consumption sensors keep their entity ids and their
statistics. The other sensors are removed and come back with the same ids when you turn
the light mode off, because your selection is remembered.

### Language

The names of sensors and devices and the notifications have the language of Home
Assistant, German or otherwise English. With *Language of the sensors* you can choose
German or English instead, during the setup or later in the settings of the integration.
Each choice shows a name as an example. The names only change when you submit the dialog.
Entity ids that already exist do not change, so dashboards and automations continue to
work. The dialogs have the language of your Home Assistant profile.

### List

Which entities exist depends on your account and your selection:

| Entity | Remark |
|---|---|
| Heating, Hot water, Cold water | Consumption since the start of the billing period. Suitable for the energy dashboard |
| Cold water without hot water | Cold water minus hot water (m³), calculated by the integration. Only if the portal has both in m³. Suitable for the energy dashboard, with history, also in light mode |
| … last month | Consumption of the last published month. Attribute: the month |
| … previous year | Same months of the previous period |
| … forecast | Estimate of the portal for the whole period |
| … current month estimate | Estimate of the portal for the running month, not measured. It is a sensor of its own and never part of the consumption or the statistics |
| Heating weather adjusted | Calculated by the portal, to compare mild and cold years. With history |
| … property average | Usually per m² or per flat. Attributes: own value and national average in the same unit |
| … national average | Reference value of the portal per m² since the start of the period, in whole numbers. Only for heating and hot water in kWh |
| … compared to property | Own value in percent of the average since the start of the period, calculated by the integration. The portal rounds heating and hot water to whole numbers, so it is rough at the beginning of a year. With history |
| … compared to property last month | The last published month alone. Only for cold water, because the other values of the portal are too rough. With history |
| … *room* | Only if the portal has values per room. In kWh, calculated from the share of the room, optionally weather adjusted. With history, each month with its own share. Attributes: share and original value |
| Data as of | Last day covered by the data |
| Last successful update | Diagnostic |
| Update now, Rebuild history | Buttons. The second one reads all billing periods again, e.g. after a correction |

### Cold water includes the hot water

The portal adds up the cold and hot water meters and shows the total as cold water.
Source: [Brunata's FAQ](https://www.brunata-metrona.de/bewohner/verbrauch-und-abrechnung/unterjaehrige-verbrauchsinformation-uvi/nutzerhilfe-zur-uvi/faq-rubriken-in-der-uebersicht/) (in German), retrieved on 2026-12-29.

So that hot water does not count twice in the Energy dashboard, choose one of these as
water source:

| Water sources | Result |
|---|---|
| only **Cold water** | all water |
| **Cold water without hot water** and **Hot water m³** | both separately, with the same price per m³ |

## Good to know

- The portal has **one measured value per month**, published some time after the end
  of the month. There is no way to get daily values. One query per day is enough.
- In the statistics, the consumption of a month is on the last hour of the month,
  because its real distribution is unknown. *Spread the consumption of a month over
  its days* divides it evenly instead. The values of the days are then calculated, not
  measured, and the totals of the months stay the same. You can switch at any time.
- Years that the portal no longer lists stay in the statistics. *Rebuild history* can
  restore them, too, as long as you do not remove the integration.
- With history import enabled and a **static price** in the Energy dashboard, choose
  *Historical costs* under *History and statistics*:
  - **Off** (default): Home Assistant books the costs in the month in which the portal
    publishes the consumption.
  - **Add missing and new months**: adds old months at the current price and assigns new
    ones to the month of the consumption. Costs that are already booked stay, even after
    a price change.
  - **Always use the current price for all months**: overwrites all imported months, also
    after every price change.

  The price on the day of the publication counts. So enter a new price only after the last
  month with the old price has appeared. Price entities and separate cost sensors are not
  changed. After a change of the price in the Energy dashboard, it takes about ten
  minutes until the costs are complete.
- Home Assistant 2027.1 has a separate source *Heat* in the Energy dashboard. If heating
  and hot water are gas sources in kWh, it offers to move them there. Costs and entered
  prices stay.
- Each billing period can have its own prices, also later when you get the bill: button
  *Enter prices* on the page of the integration. The costs of the whole period are
  calculated again with them.
  - Required: *Historical costs* is turned on, and the meters have a static price in the
    Energy dashboard. It applies to all periods without their own price.
  - If you delete a price again, the costs that were calculated with it stay. Only
    *Always use the current price for all months* replaces them with the price in the
    Energy dashboard.
  - There are two ways to add a **base fee**. Use only one of them, otherwise it counts
    twice:
    - **Included in the price** (total cost ÷ consumption): the total of the year is
      correct. But months with a high consumption contain more of the fee than months
      with a low one.
    - **As fixed costs** in the Energy dashboard, from Home Assistant 2027.1: Home
      Assistant adds them evenly per day, month or year, but only from the current period
      on. The price in the Energy dashboard must not contain the fee then.

  <img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/prices.png" width="420" alt="Form with the prices per meter and billing period">
- The integration needs one login per update, plus one for the setup.
- Rooms and comparisons of earlier months are read in the background after the setup,
  because the portal needs one request for each month. This takes about a minute.
- After an unclear login problem there is only one attempt per interval. After
  three, or immediately if the password is wrong, Home Assistant asks you to sign
  in again and stops trying. This protects your account from being locked.

## Examples

### Consumption per month

*Edit dashboard → Add card → Manual*. Use the ids of your own entities:

```yaml
type: statistics-graph
title: Heating per month
chart_type: bar
period: month
days_to_show: 730
stat_types:
  - change
entities:
  - entity: sensor.brudirekt_heating
    name: Heating
```

For the rooms, list all of them under `entities` and use `chart_type: bar-stack`.

For the costs, list the cost sensors that Home Assistant creates for the prices in the
Energy dashboard, e.g. `sensor.brudirekt_heating_cost`. With *Add missing and new months*,
the card also shows the months before the setup:

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/costs.png" width="500" alt="Costs per month for heating, hot water and cold water">

### Message on your phone

*Notify about new values* creates a notification in Home Assistant:

<img src="https://raw.githubusercontent.com/MtheK/brunata-fetcher-ha/main/docs/images/notification.png" width="420" alt="Notification in Home Assistant with the consumption of the new month">

For a message on your phone, create an automation:

```yaml
triggers:
  - trigger: state
    entity_id: sensor.brudirekt_data_as_of
    not_from: [unknown, unavailable]
    not_to: [unknown, unavailable]
actions:
  - action: notify.mobile_app_your_phone
    data:
      title: Brunata
      message: >-
        Heating last month: {{ states('sensor.brudirekt_heating_last_month', with_unit=True) }}
```

## Troubleshooting

- **The portal cannot be reached / login rejected:** Try to sign in with the
  browser. The portal sometimes has problems for a few days. The sensors keep
  their values.
- **A sensor is missing in the settings:** ⋮ → *Reconfigure* on the page of the
  integration signs in again and checks what the portal has for your account. Then the
  settings offer it.
- **History is missing:** It is added after the recorder has seen the new sensor,
  which takes about ten minutes. Sensors excluded from the recorder do not have
  statistics.
- **"History was not added":** There are older statistics with the same entity id.
  Enable *Adjust existing statistics* in the settings of the integration.
- **The statistics look wrong:** Press *Rebuild history*. It reads all billing periods
  again and corrects the consumption of every month, even if the statistics were
  deleted. It does not delete anything itself. This takes about ten minutes.
- **Something else:** Please open an
  [issue](https://github.com/MtheK/brunata-fetcher-ha/issues) and attach the
  diagnostics (device → *Download diagnostics*). They contain no identifiers,
  addresses, consumption values or credentials.

## Privacy

The credentials are stored in Home Assistant and are sent only to the portal you
selected. There are no other connections.

## Other portals and projects

"Brunata" and "Minol" are several independent portals with different systems. An
account of one does not work with another. The address of your portal tells you which
one you have:

| Portal | Address | System |
|---|---|---|
| [Munich](#munich) | nutzerportal.brunata-muenchen.de | BRUdirekt |
| [Cologne](#cologne-and-hürth) | online.brunata-koeln.de | BRUNATA online portal |
| [Hürth](#cologne-and-hürth) | online.brunata-huerth.de | BRUNATA online portal |
| [Hamburg](#hamburg) | portal.brunata-hamburg.de | BRUNATA online portal, newer variant |
| [Denmark and other countries](#denmark-and-other-countries) | online.brunata.com | Brunata Online |
| [Minol](#minol) | webservices.minol.com<br>portal.minol.com | Minol |
| Luxembourg | portal.brunata.lu | own app, no project known |

The projects are independent. The lists are based on their descriptions and code in
December 2026, they were not tested here. Without a note, a project is an integration
for Home Assistant. Is one missing or outdated? Please open an
[issue](https://github.com/MtheK/brunata-fetcher-ha/issues).

### Munich

All of these read the same data services of the portal (SAP UI5, OData), without a
browser:

| Project | Type | Cold water | Rooms | Earlier months in the statistics |
|---|---|---|---|---|
| **This integration** | Integration | yes | yes | of the sensors themselves, on the last hour of the month or spread over its days |
| [klaffka/brunata-nutzerportal](https://github.com/klaffka/brunata-nutzerportal) | Integration | – | yes | – |
| [theomega/ha-brunata-muenchen](https://github.com/theomega/ha-brunata-muenchen) | Integration | yes | – | separate, spread over the hours |
| [IPIROIPIHIECY/HA-Brunata](https://github.com/IPIROIPIHIECY/HA-Brunata) | Integration | yes | yes | separate |
| [fjfricke/brunata](https://github.com/fjfricke/brunata) | Integration | – | yes | separate |
| [ChristophHornung/brunata-fetcher-ha-addon](https://github.com/ChristophHornung/brunata-fetcher-ha-addon) | Add-on, MQTT | yes | yes | of the sensors themselves, spread over the days |

Other projects for this portal:

- [fjfricke/brunata-api](https://github.com/fjfricke/brunata-api): Python client
- [MtheK/brunata-fetcher-ha-addon](https://github.com/MtheK/brunata-fetcher-ha-addon): add-on, predecessor of this integration, not maintained

### Cologne and Hürth

Web app with its own data service:

- [baku404/brunata-koeln-ha](https://github.com/baku404/brunata-koeln-ha)
- [aliko100/brunata-connect](https://github.com/aliko100/brunata-connect): integration that installs its own add-on
- [alexanderhorner/heat-water-meter](https://github.com/alexanderhorner/heat-water-meter): own dashboard, no Home Assistant

### Hamburg

Like Cologne and Hürth, but newer and with a "not a robot" check at the login:

- [StevenKRT/brunata-hamburg-ha](https://github.com/StevenKRT/brunata-hamburg-ha)

### Denmark and other countries

REST interface with a Keycloak login:

- [MSL-DA/brunata_online](https://github.com/MSL-DA/brunata_online)
- [patricklind/brunata-to-home-assistant](https://github.com/patricklind/brunata-to-home-assistant)
- [maxxkrakoa/home-assistant-brunata-online](https://github.com/maxxkrakoa/home-assistant-brunata-online)
- [rien/brunata](https://github.com/rien/brunata)
- [jjunker/ha-brunata-online](https://github.com/jjunker/ha-brunata-online)
- [moskms/Brunata](https://github.com/moskms/Brunata)
- [vondk/brunata_hacs](https://github.com/vondk/brunata_hacs)
- [luttermann/brunata_online](https://github.com/luttermann/brunata_online): API only

### Minol

SAP NetWeaver with an Azure B2C login:

- [weena12/ha-minol](https://github.com/weena12/ha-minol)
- [jimjaeger/ha-minol](https://github.com/jimjaeger/ha-minol)
- [andyblenk/ha-minol-verbrauchsanzeige](https://github.com/andyblenk/ha-minol-verbrauchsanzeige)
- [BastiOfBerlin/ha-minol](https://github.com/BastiOfBerlin/ha-minol)
- [Asdoos/Minol](https://github.com/Asdoos/Minol)
- [Gr4ph1xZ/Minol-MQTT-Bridge](https://github.com/Gr4ph1xZ/Minol-MQTT-Bridge): add-on
- [23Phantom08/ha_addons](https://github.com/23Phantom08/ha_addons): add-on

## Development

```bash
python3.14 -m venv .venv && . .venv/bin/activate
pip install -r requirements_test.txt
pytest
ruff check . && ruff format --check .
```

The tests run against a fake portal (`tests/fake_portal.py`) with synthetic data.
Never commit real responses of the portal. Changes to the README belong in both
languages.

## Thanks

- [@ChristophHornung](https://github.com/ChristophHornung) developed the add-on much
  further. This integration gratefully adopts functions from there: rooms, weather
  adjustment, the estimate for the running month and the comparison with the property.
  The [documentation of the portal](https://github.com/ChristophHornung/brunata-fetcher-ha-addon/blob/main/docs/portal-api.md)
  in that project was a great help.
- [@Elenjen](https://github.com/Elenjen) had the idea for the monthly statistics in a
  pull request for the add-on.
- [@Largelos](https://github.com/Largelos) had the idea for the costs of the history and
  wrote the first version of it.
- Two ideas came from other integrations for Munich: adding new rooms automatically from
  [klaffka/brunata-nutzerportal](https://github.com/klaffka/brunata-nutzerportal), and
  keeping months that the portal no longer lists from
  [theomega/ha-brunata-muenchen](https://github.com/theomega/ha-brunata-muenchen).
- Everyone who reported problems and ideas for the add-on.

## License

[MIT](LICENSE)
