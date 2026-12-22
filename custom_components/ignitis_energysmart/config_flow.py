"""Config flow: sign in at login.ignitis.lt and paste the link it ends on."""

from __future__ import annotations

from collections.abc import Mapping
from datetime import date
import logging
from typing import Any

from homeassistant.components import persistent_notification
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
    OptionsFlowWithReload,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    DateSelector,
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    SelectOptionDict,
    SelectSelector,
    SelectSelectorConfig,
    TextSelector,
    TextSelectorConfig,
)
import voluptuous as vol

from .api import (
    EnergySmartApi,
    EnergySmartAuthError,
    EnergySmartError,
    generate_private_key,
    parse_state,
)
from .bank_history import BankHistoryError, async_import_bank_history
from .const import (
    CONF_ACCESS_TOKEN,
    CONF_CALLBACK,
    CONF_OBJECT_ID,
    CONF_OBJECT_NAME,
    CONF_PRIVATE_KEY,
    CONF_REFRESH_TOKEN,
    CONF_RESET_DATE,
    CONF_RESET_YEARS,
    CONF_USER_ID,
    DEFAULT_LOGIN_URL,
    DOMAIN,
    MAX_RESET_YEARS,
)
from .cycle import ResetCycle

_LOGGER = logging.getLogger(__name__)

_LOGIN_SCHEMA = vol.Schema({vol.Required(CONF_CALLBACK): TextSelector()})


def _object_label(obj: dict[str, Any]) -> str:
    name, address = obj.get("name"), obj.get("address")
    if name and address:
        return f"{name} ({address})"
    return str(name or address or obj.get("uoid"))


class EnergySmartConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Ignitis EnergySmart."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Configure → reset cycle, or import stored-energy history."""
        return EnergySmartOptionsFlow()

    def __init__(self) -> None:
        self._private_key: str | None = None
        self._login_url: str | None = None
        self._tokens: dict[str, Any] = {}
        self._objects: dict[str, dict[str, Any]] = {}

    async def _async_sign_in(
        self, user_input: dict[str, Any] | None, errors: dict[str, str]
    ) -> bool:
        """Exchange the pasted link for tokens; True on success."""
        api = EnergySmartApi(async_get_clientsession(self.hass))
        if self._private_key is None:
            self._private_key = await self.hass.async_add_executor_job(generate_private_key)
        if self._login_url is None:
            self._login_url = await api.login_url()
        if user_input is None:
            return False
        state = parse_state(user_input[CONF_CALLBACK])
        if state is None:
            errors[CONF_CALLBACK] = "invalid_link"
            return False
        try:
            self._tokens = await api.sign_in(state, self._private_key)
        except EnergySmartAuthError:
            errors["base"] = "link_refused"
            return False
        except EnergySmartError as err:
            _LOGGER.warning("Sign-in failed: %s", err)
            errors["base"] = "cannot_connect"
            return False
        user = self._tokens.get("user") or {}
        self._objects = {
            str(obj["uoid"]): obj
            for obj in user.get("objects") or []
            if isinstance(obj, dict) and obj.get("uoid") is not None
        }
        return True

    def _login_form(self, step_id: str, errors: dict[str, str]) -> ConfigFlowResult:
        return self.async_show_form(
            step_id=step_id,
            data_schema=_LOGIN_SCHEMA,
            errors=errors,
            description_placeholders={"login_url": self._login_url or DEFAULT_LOGIN_URL},
        )

    def _entry_data(self, object_id: str) -> dict[str, Any]:
        user = self._tokens.get("user") or {}
        obj = self._objects[object_id]
        return {
            CONF_PRIVATE_KEY: self._private_key,
            CONF_ACCESS_TOKEN: self._tokens["accessToken"],
            CONF_REFRESH_TOKEN: self._tokens["refreshToken"],
            CONF_USER_ID: str(user.get("id", "")),
            CONF_OBJECT_ID: object_id,
            CONF_OBJECT_NAME: obj.get("name") or obj.get("address") or object_id,
        }

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the sign-in instructions and take the pasted link."""
        errors: dict[str, str] = {}
        if not await self._async_sign_in(user_input, errors):
            return self._login_form("user", errors)
        if not self._objects:
            return self.async_abort(reason="no_objects")
        if len(self._objects) == 1:
            return await self._async_create(next(iter(self._objects)))
        return await self.async_step_object()

    async def async_step_object(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Pick the metering object when the account has several."""
        if user_input is not None:
            return await self._async_create(user_input[CONF_OBJECT_ID])
        options = [
            SelectOptionDict(value=oid, label=_object_label(obj))
            for oid, obj in self._objects.items()
        ]
        return self.async_show_form(
            step_id="object",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_OBJECT_ID): SelectSelector(
                        SelectSelectorConfig(options=options)
                    )
                }
            ),
        )

    async def _async_create(self, object_id: str) -> ConfigFlowResult:
        await self.async_set_unique_id(object_id)
        self._abort_if_unique_id_configured()
        data = self._entry_data(object_id)
        return self.async_create_entry(title=data[CONF_OBJECT_NAME], data=data)

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """The saved sign-in was refused: sign in again."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Same sign-in as setup; keeps the entry, replaces key and tokens."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if not await self._async_sign_in(user_input, errors):
            return self._login_form("reauth_confirm", errors)
        object_id = str(entry.data[CONF_OBJECT_ID])
        if object_id not in self._objects:
            return self.async_abort(reason="wrong_account")
        data = self._entry_data(object_id)
        return self.async_update_reload_and_abort(
            entry,
            data_updates={
                CONF_PRIVATE_KEY: data[CONF_PRIVATE_KEY],
                CONF_ACCESS_TOKEN: data[CONF_ACCESS_TOKEN],
                CONF_REFRESH_TOKEN: data[CONF_REFRESH_TOKEN],
            },
        )


class EnergySmartOptionsFlow(OptionsFlowWithReload):
    """Set the reset cycle, or rebuild the stored-energy history from ESO's table."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Choose what to configure."""
        return self.async_show_menu(step_id="init", menu_options=["reset_cycle", "history"])

    async def async_step_reset_cycle(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """When the stored energy starts again from zero."""
        errors: dict[str, str] = {}
        cycle = ResetCycle.from_options(self.config_entry.options)
        reset, years = cycle.reset.isoformat(), cycle.years
        if user_input is not None:
            reset, years = user_input[CONF_RESET_DATE], int(user_input[CONF_RESET_YEARS])
            if date.fromisoformat(reset).day == 1:
                return self.async_create_entry(
                    data={
                        **self.config_entry.options,
                        CONF_RESET_DATE: reset,
                        CONF_RESET_YEARS: years,
                    }
                )
            errors[CONF_RESET_DATE] = "not_month_start"
        return self.async_show_form(
            step_id="reset_cycle",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_RESET_DATE, default=reset): DateSelector(),
                    vol.Required(CONF_RESET_YEARS, default=years): NumberSelector(
                        NumberSelectorConfig(
                            min=1, max=MAX_RESET_YEARS, step=1, mode=NumberSelectorMode.BOX
                        )
                    ),
                }
            ),
            errors=errors,
        )

    async def async_step_history(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Paste ESO's month-end table."""
        errors: dict[str, str] = {}
        if user_input is not None:
            coordinator = getattr(self.config_entry, "runtime_data", None)
            if coordinator is None:
                errors["base"] = "not_ready"
            else:
                try:
                    summary = await async_import_bank_history(
                        self.hass, coordinator, user_input["table"]
                    )
                except BankHistoryError as err:
                    errors["base"] = str(err.args[0])
                else:
                    persistent_notification.async_create(
                        self.hass,
                        summary,
                        title="Stored-energy history imported",
                        notification_id=f"{DOMAIN}_history_{self.config_entry.entry_id}",
                    )
                    return self.async_create_entry(data=dict(self.config_entry.options))
        return self.async_show_form(
            step_id="history",
            data_schema=vol.Schema(
                {vol.Required("table"): TextSelector(TextSelectorConfig(multiline=True))}
            ),
            errors=errors,
        )
