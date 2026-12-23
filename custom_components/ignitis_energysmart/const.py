"""Constants for Ignitis EnergySmart. No Home Assistant imports."""

from __future__ import annotations

from datetime import date, timedelta

DOMAIN = "ignitis_energysmart"

API_BASE = "https://energy-smart-api.ignitis.lt/api"
DEFAULT_LOGIN_URL = "https://login.ignitis.lt/"
CALLBACK_PREFIX = "energysmart://auth/login/callback"
TIMEZONE = "Europe/Vilnius"

# Config entry data keys.
CONF_PRIVATE_KEY = "private_key"
CONF_REFRESH_TOKEN = "refresh_token"
CONF_ACCESS_TOKEN = "access_token"
CONF_USER_ID = "user_id"
CONF_OBJECT_ID = "object_id"
CONF_OBJECT_NAME = "object_name"
CONF_CALLBACK = "callback"

# Options: the reset cycle. The defaults are the Lithuanian rules (Renewable Energy
# Law, art. 20-1 par. 2): stored energy is kept for two years, from 1 April to
# 31 March, and what is left then is not carried over. The last reset: 1 April 2026.
CONF_RESET_DATE = "reset_date"
CONF_RESET_YEARS = "reset_years"
DEFAULT_RESET_DATE = date(2026, 4, 1)
DEFAULT_RESET_YEARS = 2
MAX_RESET_YEARS = 10

# How often the balance is fetched. The service publishes the previous day's
# data once a day (in the evening), so a few polls a day are plenty.
UPDATE_INTERVAL = timedelta(hours=3)
# Renew the access token (valid 24 h) when it has less than this left.
TOKEN_RENEW_MARGIN = timedelta(hours=1)

# History import: hourly data in chunks of this many days, one second apart.
HISTORY_CHUNK_DAYS = 7
HISTORY_REQUEST_GAP = 1.0
# Hours missing between stored ones are asked for again this far back from the newest one.
HISTORY_RECHECK_DAYS = 30
# Used when the service does not say where its hourly data starts.
HISTORY_FALLBACK_START = date(2023, 1, 1)

# Run-out forecast: this month's average once it has this many days of data,
# otherwise the last FORECAST_FALLBACK_DAYS days of hourly flows with this kept share.
FORECAST_MIN_MONTH_DAYS = 7
FORECAST_FALLBACK_DAYS = 14
FORECAST_FALLBACK_SHARE = 0.62
# A drain so slow that the stored energy would last longer than this is no forecast.
FORECAST_MAX_DAYS = 3650

STAT_IMPORT = "grid_import"
STAT_EXPORT = "grid_export"
