# Ignitis EnergySmart — Home Assistant integration

[![Open your Home Assistant instance and open a repository in the Marketplace.](https://my.home-assistant.io/badges/marketplace_repository.svg)](https://my.home-assistant.io/redirect/marketplace_repository/?owner=jut-a&repository=ha-ignitis-energysmart&category=integration)
[![Open your Home Assistant instance and start setting up a new integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=ignitis_energysmart)

Unofficial Home Assistant integration for **Ignitis EnergySmart**. For solar owners on
net metering (*gaminantis vartotojas*) it brings the **energy stored in the grid**
(*Sukaupta tinkle*, the ESO storage bank) into Home Assistant, updated **every day** instead
of once a month. It also imports your smart meter's **hourly grid import and export** as
long-term statistics, back to the start of the data the service keeps.

You sign in once with Smart-ID, Mobile-ID or your bank. No password is stored and no
one-time e-mail codes are needed: the sign-in renews itself.

**Lietuviškai:** neoficiali Home Assistant integracija Ignitis EnergySmart paslaugai.
Gaminantiems vartotojams rodo tinkle sukauptą elektros energiją (ESO pasaugojimą), kuri
atnaujinama kasdien, ir importuoja išmaniojo skaitiklio valandinius iš tinklo paimtos ir
į tinklą patiektos energijos duomenis. Prisijungiama vieną kartą per Smart-ID, Mobile-ID
arba banką; slaptažodis nesaugomas, el. pašto kodų nereikia.

> **Unofficial.** Not affiliated with or endorsed by AB „Ignitis grupė", UAB „Ignitis"
> or AB „Energijos skirstymo operatorius" (ESO). It uses the same Ignitis EnergySmart
> service as the EnergySmart mobile app, which can change without notice.

## Features

- **Stored energy** sensor: the balance you have in the grid now (the same number the
  EnergySmart app shows as *Sukaupta tinkle*).
- **Stored energy at month start**: ESO's closing balance of the last finished month (the
  number in the *Sukaupta energija* table at mano.eso.lt).
- **Stored energy change this month**: what this month has added or taken so far.
- **Stored energy days left** and **Stored energy runs out** (date): when the bank empties
  at the current average drain (this month's average daily change; in a month's first days
  the last two weeks of hourly data). *Unknown* while the bank is filling. The attribute
  `before_reset` tells whether that is before the next reset.
- **Stored energy resets**: the date the stored energy next starts again from zero. The
  Lithuanian rules are preset; the cycle can be changed (see [Reset cycle](#reset-cycle)).
- **Data through**: the last day included (the service publishes each day's meter data
  about a day later). Its attributes carry the 30-day average / min / max daily use and the
  comparison with similar homes that the app shows.
- **Stored-energy history**: paste ESO's month-end table and the hourly curve of past
  months is rebuilt into the stored-energy sensor's history (see below).
- **Hourly grid import and export** as external statistics
  (`ignitis_energysmart:grid_import_<object>` and `…:grid_export_<object>`): history is
  imported on first start, new days are added as they are published. Use them in statistics
  graphs, or as the grid source of the Energy dashboard if you have no local meter.
- UI setup in English and Lithuanian, re-sign-in from the integration page when needed,
  diagnostics with secrets removed. No extra Python requirements.

## Requirements

- Electricity bought from **Ignitis**, with the object visible in the
  [EnergySmart app](https://play.google.com/store/apps/details?id=lt.ignitis.smartapp)
  (a smart meter is needed for the hourly data).
- For the stored-energy sensors: a prosumer (net metering) agreement. Without one those
  sensors stay *unknown*; the hourly statistics still work.
- Smart-ID, Mobile-ID or a Lithuanian bank to sign in at `login.ignitis.lt`.
- A desktop browser with developer tools (Chrome, Edge, Firefox or Safari) for the one-time
  sign-in.
- Home Assistant 2025.11 or newer.

## Installation

**Marketplace / HACS:** add `https://github.com/jut-a/ha-ignitis-energysmart` as a custom
repository (category *Integration*), install **Ignitis EnergySmart**, restart Home Assistant.

**Manual:** copy `custom_components/ignitis_energysmart` into your
`config/custom_components/` and restart Home Assistant.

## Setup

1. **Settings → Devices & services → Add integration → Ignitis EnergySmart.**
2. In a **private** browser window press **F12** and open the **Console** tab.
3. Open `https://login.ignitis.lt/` in that window and sign in with Smart-ID, Mobile-ID or
   your bank.
4. After you confirm, the page hands the sign-in to the EnergySmart app with a link that
   starts with `energysmart://auth/login/callback?state=`. A desktop browser can't open it,
   so the console shows an error like
   `Failed to launch 'energysmart://auth/login/callback?state=…'`.
   Copy that whole link (or just the `state` value).
5. Paste it into the setup dialog **within a few minutes** (the link works once).
6. If your account has several objects, pick one. Add the integration again for the others.

The first start imports the hourly history in the background, one week per request, one
request a second (a few minutes for three years). The sensors work straight away.

### When Home Assistant asks you to sign in again

If Ignitis stops accepting the saved sign-in (for example after a long outage), the
integration shows *Re-authentication required*. Repeat steps 2–5 from the integration's
page; the entities and statistics are kept.

## Reset cycle

Stored energy does not last forever. Under the
[current Lithuanian rules](https://ignitis.lt/dvipuse-apskaita-net-metering) (Renewable
Energy Law, art. 20¹) it is kept for **two years, from 1 April to 31 March**, the same dates
for everyone regardless of when the solar plant was connected. What is left at the end is
not carried over; the supplier pays compensation for it. The current period started on
1 April 2026, so the next reset is **1 April 2028**.

This is preset. If the rules change, or yours differ, set it under **Settings → Devices &
services → Ignitis EnergySmart → Configure → Reset cycle**: pick the first day of any
period (past or coming, always the first of a month) and the length in years. The cycle
sets the *Stored energy resets* date and where the history import below starts from zero;
it does not change the balance itself, which comes from the service.

## Importing stored-energy history

The service only reports today's balance. ESO's portal keeps the month-end balances:

1. At [mano.eso.lt](https://mano.eso.lt/consumption) open *Vartojimas*, tick
   **Sukauptas energijos kiekis** and open the data table (*Rodyti duomenų lentelę*).
   Copy the rows (`2025 m. gruodis 1234.56 kWh` …); repeat for earlier years if you want.
2. Wait until the hourly history import has finished (*Developer tools → Statistics*, the
   grid import statistic reaches yesterday).
3. **Settings → Devices & services → Ignitis EnergySmart → Configure → Import
   stored-energy history**, paste, submit.

Between two month-ends the balance follows the hourly export and import. Each month's
kept share is measured from its two month-ends, so the curve meets ESO's figure at every
month-end. In the first month of a new period (see [Reset cycle](#reset-cycle)) it starts
from zero; if ESO's figures say otherwise they win, and the month is marked. The history is
written only for the time before the sensor was created, never over live data, and pasting
again replaces it. A notification lists every month with its kept share, and what was left
out:

- a month without the previous month-end, or without (nearly) all of its hourly data;
- a row with more than one number after the month (another series copied along);
- a newest month that still reads 0 because ESO has not closed it yet (in the first month
  of a new period too, when its hourly data shows it cannot have ended empty);
- the days after the last month-end, unless that month-end is last month's (or the one
  before, in a month's first days). They are built with the last measured share.

## How the stored-energy numbers fit together

`Stored energy = Stored energy at month start + Stored energy change this month`.

The monthly change is the energy you exported this month, multiplied by the share your
settlement method lets you keep (for example 63 % on ESO method III in 2026), minus the
energy you imported. ESO's month-end balance appears in *at month start* once the month is
closed, usually in the first days of the next month.

## Sign-in and security

- Setup creates a key pair for your Home Assistant. Its public half is registered at sign-in;
  each renewal is signed with the private half. Your Home Assistant shows up in Ignitis as a
  separate device, alongside your phone.
- The access token lasts 24 hours and is renewed automatically. Every renewal returns a new
  refresh token, which is saved straight away; the old one stops working.
- The key and the tokens are stored in Home Assistant's config entry (`.storage/`), never in
  the logs. Diagnostics remove them. Removing the integration deletes them.
- Nothing is sent anywhere except `energy-smart-api.ignitis.lt`.

## Why not ESO directly?

mano.eso.lt sessions are ordinary browser sessions that end after a few hours without use,
and every new sign-in needs a one-time code by e-mail or a Smart-ID / bank confirmation.
Polling it unattended therefore needs access to a mailbox (see
[hass-eso](https://github.com/algirdasc/hass-eso), which does that, also reads the
month-end stored-energy figure from mano.eso.lt, and works for customers of any supplier).
EnergySmart keeps a renewable sign-in and has the balance daily, but only for Ignitis
customers.

## Troubleshooting

- **"Ignitis did not accept the link"**: it was older than a few minutes or already used.
  Sign in again in a new private window.
- **Which part to paste**: the link alone or the whole console line, both work.
- **No `energysmart://` link in the console**: tick *Preserve log* in the Console (and
  Network) tab before signing in; in the Network tab the last request's `Location` header
  has the link too.
- **Stored-energy sensors are *unknown***: the object has no net-metering balance.
- Debug logging:
  ```yaml
  logger:
    logs:
      custom_components.ignitis_energysmart: debug
  ```

## Credits

The statistics import follows ideas from
[algirdasc/hass-eso](https://github.com/algirdasc/hass-eso) (ESO / Ignitis energy
statistics for Home Assistant): writing the provider's hourly data as external statistics
whose running sum continues from the last stored hour, backfilling history in chunks, and
exposing the storage-bank balance as a sensor. Its Ignitis provider also showed where the
EnergySmart service reports hourly usage and the stored-energy balance. No code was copied.

## License

[MIT](LICENSE)
