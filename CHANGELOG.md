# Changelog

## 0.4.2

- Works with Home Assistant 2027.1, which stores the Energy dashboard in another format.
  With older versions of this integration, *Historical costs* and *Enter prices* fail
  there, and if *Historical costs* is turned on, new months are missing in the history
- Supports the new source *Heat* of Home Assistant 2027.1. It offers to move heating and
  hot water there if they are gas sources in kWh. Costs and entered prices stay
- Entered prices keep the unit they were entered for, also if the meter is shown in MWh
  and moves from gas to heat
- *Enter prices* and the README explain how to add a base fee without counting it twice

## 0.4.1

- Fixed: costs stayed at 0 until the next update after a static price was added in the
  Energy dashboard. Now they follow about ten minutes after a change there, and whenever
  you submit the settings, even without a change
- *Historical costs*: *Recalculate all months* is now called *Always use the current price
  for all months*, because it also applies to later price changes
- After you submit the settings, a message tells what is running now and how long it can
  take, like after entering prices
- Shorter explanations in the dialogs

## 0.4.0

- New sensor for cold water without hot water, with history, to show both separately in
  the Energy dashboard. The portal adds the hot water to the cold water, so hot water
  counts twice if both are water sources. The dialogs and the README now say so. Existing
  setups: turn the sensor on under *Consumption sensors* in the settings
- The dialogs show more clearly where to enter the prices of each billing period
- Prices for each billing period: the button *Enter prices* on the page of the integration
  opens a form for all periods of the portal. Their costs are calculated again, also when
  the bill arrives later. Requires *Historical costs* and a static price in the Energy
  dashboard

## 0.3.0

- New option *Historical costs* for a static price in the Energy dashboard, off by
  default. It adds the costs of the months before the setup and assigns the costs of new
  months to the month of the consumption. Idea and first version by
  [@Largelos](https://github.com/Largelos)
- README: example for the costs per month

## 0.2.2

- The dialogs show an example for each language of the sensors, and the settings say that
  the names only change when you submit the dialog
- README: clearer overview of the other portals and projects

## 0.2.1

- New option for the language of sensors, devices and notifications, independent of the
  language of Home Assistant
- The names of the meters in the dialogs have the same language as the texts around them
- The dialogs hide the additional sensors in light mode (Home Assistant 2026.11 or newer)
- Dialogs and notifications write numbers and dates in the language of the user and with
  the same number of decimals as the sensors
- The setup can stop the add-on and disable its start on boot
- The message that the add-on is still active appears immediately, not only after the
  next update
- Categories in the manifest, to find the integration in the Marketplace

## 0.2.0

First public version, successor of the add-on
[brunata-fetcher-ha-addon](https://github.com/MtheK/brunata-fetcher-ha-addon) 0.2.x.

- Reads the portal directly, without browser, add-on and MQTT
- Checks portal and account during setup and offers only existing data
- Consumption in all units of the portal, with a device for each meter and each room
- Adds the whole history to the long-term statistics and assigns new values to the
  month they belong to. Optional: spread evenly over the days of the month
- Optional: last month, previous year, forecast, estimate for the current month,
  weather adjusted heating, rooms in kWh, comparison with the property and the
  national average
- Optional: light mode with a single device and only the measured values
- Optional: notification in Home Assistant when the portal has a new month or a new
  meter
- New rooms get their sensors and their history automatically
- Keeps the history of years that the portal no longer lists
- Takes over the entities of the add-on and of Christoph Hornung's version of it,
  including history and statistics
- Requires Home Assistant 2026.5 or newer
