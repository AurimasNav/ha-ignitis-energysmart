# ha-ignitis-energysmart — working notes

Home Assistant custom integration (domain `ignitis_energysmart`) for the Ignitis EnergySmart
service: the net-metering stored-energy balance ("Sukaupta tinkle") and hourly grid
import/export. Intended public repo: https://github.com/jut-a/ha-ignitis-energysmart.

## Layout

- `custom_components/ignitis_energysmart/` — the integration (HACS layout)
  - `api.py` — aiohttp client + key/signature/token helpers. No Home Assistant imports.
  - `history.py` — hourly records → `HourPoint`s (DST-safe), summary dates. No HA imports.
  - `const.py` — no HA imports.
  - `cycle.py` — `ResetCycle` (a reset date + length in years, from the entry options; defaults
    = the Lithuanian rules in `const.py`). The only place that knows when the bank resets. No
    HA imports.
  - `coordinator.py` — token renewal (stores the rotated refresh token first) + the balance poll.
  - `statistics.py` — external statistics `ignitis_energysmart:grid_{import,export}_<object>`,
    resumed from the last stored hour and its sum; complete days only. Gaps in the last 30
    stored days are asked for again and filled in one write (`fill_gaps` in `history.py`).
  - `bank.py` — ESO month-end table parser + hourly stored-energy rebuild. No HA imports.
  - `bank_history.py` — writes the rebuilt curve into the stored-energy sensor's statistics
    (`async_import_statistics`, mean/min/max, only hours before the entity's `created_at`).
  - `config_flow.py` — user (paste the `energysmart://…?state=` link) → object, reauth;
    options flow = menu: reset cycle (saving reloads the entry, `OptionsFlowWithReload`, so
    never add an update listener) / history paste form (summary as a persistent notification).
  - `sensor.py`, `diagnostics.py`, `icons.json`, `translations/{en,lt}.json` (no strings.json).
  - `brand/icon.png` (256 px), `icon@2x.png` (512 px) — original battery + bolt glyph, no
    Ignitis or Home Assistant logos.
- `docs/*.svg` — README pictures (absolute raw.githubusercontent.com URLs, so HACS shows them).
  Every figure in them is invented; `configure.svg` repeats the texts of `translations/en.json`,
  `dashboard.svg` shows the README's sample dashboard. Change them together.

## Service facts

- Base `https://energy-smart-api.ignitis.lt/api`. `GET general/settings/android` (public)
  → `ignLoginUrl` (`https://login.ignitis.lt/`).
- Sign-in: the login page ends on `energysmart://auth/login/callback?state=<uuid>`;
  `POST users/ign/token` (form `state`, `publicKey` = base64 X.509 SPKI DER of a P-256 key)
  → `{accessToken (JWT, 24 h), refreshToken (JWT, 10 y), user{id, objects[{uoid, name,
  address}], …}}`.
- Renewal: `POST users/ign/refresh` (form `refreshToken`, `challenge` = UTC ISO time with Z,
  `signature` = base64 DER ECDSA-SHA256 of the challenge, `platform=android`) → new pair;
  **the refresh token rotates every time**.
- Statuses: a refused access or refresh token → 401; an unknown `state` on
  `users/ign/token` → 400. Only 400/401/403 on the two sign-in calls and 401/403 on data
  reads mean "sign in again" (`EnergySmartAuthError`); 408/429/5xx are passing faults.
- Data: `GET v2/objects/usage/<uoid>/day?dateFrom&dateTo&interval=hour` with
  `Authorization: Bearer`. `data[]` {startTime local, consumed, supplied}, `summary`
  {last_date, data_range_by_interval.hour.min, data_updated_at}, `exportBalance` {balance,
  lastAccumulatedConsumptionAmount/Period, liveAccumulatedConsumptionAmount/From/To}.
  `balance = last + live`; `live = kept share × export − import` (checked against the hourly
  data). Keep chunks ≤ 7 days. `exportBalance` is always today's — the dates requested don't
  change it, so history only comes from ESO's month-end table. `GET v2/objects/summary/<uoid>`
  → 30-day avg/min/max daily use; `trends.similar` in the usage body → similar homes.

## Hard rules

1. **Persist the new refresh token before doing anything else** with a renewal result; a
   lost token means the user has to sign in again. Never renew in two places at once (the
   coordinator's lock is the only path). The renewal runs in its own shielded task so a
   cancelled caller (reload, shutdown) can't drop the answer; keep it that way.
2. **No personal data in the repo**: no tokens, keys, `state` values, object ids (uoid),
   addresses, names, e-mails or captured responses — in code, tests, docs, commits or
   issues. That includes figures from a real account: balances, month-end tables, meter
   readings, import/export totals, the date its data starts. Invent the numbers in tests
   and examples. Use placeholders (`123456`, `00000000-1111-4222-8333-444444444444`,
   `2025 m. gruodis 1234.56 kWh`).
3. Never log tokens, the private key or the pasted link.
4. Keep `requirements: []` — Home Assistant ships aiohttp and cryptography.
5. Everything runs in the event loop; no blocking I/O (key generation goes to the executor).
6. Never commit, tag or push without the owner's explicit approval; propose the message first.

## Testing

- `pytest` — `tests/test_api.py`, `tests/test_history.py`, `tests/test_bank.py`,
  `tests/test_cycle.py` load the HA-free modules by file path (`requirements_test.txt`:
  aiohttp, cryptography, pytest, pytest-asyncio — the async tests need the last one). An
  autouse fixture fails any test during which HA logs a deprecation naming this integration
  (only matters once HA's test kit is installed).
- `ruff check .` (config in `pyproject.toml`).
- `script/check_ha_imports.py` — imports every module against the installed HA and fails
  on import errors or deprecations; `.github/workflows/ha-beta.yaml` runs it weekly on the
  newest HA (beta included).
- Live: symlink `custom_components/ignitis_energysmart` into a HA config and **restart HA**.
  Check the sensors, then the statistics in Developer tools → Statistics.

## Releasing

Same as the owner's other integrations: bump `version` in `manifest.json` (semver, 0.x),
add the CHANGELOG entry, PR + squash-merge, commit messages with **no `Co-Authored-By`
trailer**, tag exactly the manifest version (no `v`), publish a full GitHub release with the
changelog entry. Validate workflow (hassfest + HACS) must be green; never add `ignore:` to
the HACS action.
