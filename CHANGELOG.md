# Changelog

## Unreleased

### Fixed
- Hourly import and export: a day the service publishes after later ones is filled in on a
  later poll (up to 30 days back). Before, it stayed missing for good.

## 0.1.1

### Added
- README: pictures of how it works, a reset period, the history import and the Configure pages,
  and a sample dashboard. All figures in them are invented.

## 0.1.0

### Added
- First version. UI setup: sign in at login.ignitis.lt (Smart-ID, Mobile-ID or bank) and
  paste the link the page ends on; pick the object when the account has several.
  Re-authentication from the integration page when the saved sign-in stops working.
- Sensors: stored energy (daily), stored energy at month start, stored energy change this
  month, data through.
- Hourly grid import and export as external statistics, with a background backfill of the
  whole hourly history on first start.
- Run-out forecast: stored energy days left and the date it runs out.
- Reset cycle: *Stored energy resets* date sensor, and Configure → Reset cycle (date picker
  and length in years), preset to the Lithuanian rules (two years from 1 April 2026).
- Daily-use summary and the similar-homes comparison as attributes of *Data through*.
- Configure → import stored-energy history: paste ESO's month-end table; the hourly curve
  between month-ends is rebuilt from the hourly data (kept share measured per month,
  starting from zero where the reset cycle does) and written into the stored-energy
  sensor's statistics, before the sensor's creation only. Months with incomplete hourly
  data, rows with more than one number and a not-yet-closed newest month are left out and
  listed.
- Diagnostics with keys, tokens and names removed. English and Lithuanian translations.
