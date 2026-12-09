"""Config flow for the Synology Backup integration."""

from __future__ import annotations

from collections.abc import Mapping
import logging
from typing import Any

import aiohttp
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    NumberSelector,
    NumberSelectorConfig,
    NumberSelectorMode,
    TextSelector,
    TextSelectorConfig,
    TextSelectorType,
)
from homeassistant.util import dt as dt_util
import probatio as vol

from .api import DsmInfo, SynologyAuthError, SynologyBackupApi, SynologyConnectionError
from .const import (
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SCHEDULED_TASKS,
    CONF_STALE_HOURS,
    DEFAULT_PORT,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_SCHEDULED_TASKS,
    DEFAULT_STALE_HOURS,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    MAX_SCAN_INTERVAL_MINUTES,
    MAX_STALE_HOURS,
    MIN_SCAN_INTERVAL_MINUTES,
    MIN_STALE_HOURS,
)
from .coordinator import SynologyBackupConfigEntry

_LOGGER = logging.getLogger(__name__)

PASSWORD_SELECTOR = TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD))


def _user_schema(defaults: Mapping[str, Any]) -> vol.Schema:
    return vol.Schema(
        {
            vol.Required(CONF_HOST, default=defaults.get(CONF_HOST, "")): str,
            vol.Required(CONF_PORT, default=defaults.get(CONF_PORT, DEFAULT_PORT)): vol.All(
                vol.Coerce(int), vol.Range(min=1, max=65535)
            ),
            vol.Required(
                CONF_VERIFY_SSL, default=defaults.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
            ): bool,
            vol.Required(vol.Secret(CONF_USERNAME), default=defaults.get(CONF_USERNAME, "")): str,
            vol.Required(vol.Secret(CONF_PASSWORD)): PASSWORD_SELECTOR,
        }
    )


async def validate(hass: HomeAssistant, data: Mapping[str, Any]) -> DsmInfo:
    """Log in once, read model and serial, log out again."""
    api = SynologyBackupApi(
        async_get_clientsession(hass, verify_ssl=bool(data[CONF_VERIFY_SSL])),
        str(data[CONF_HOST]).strip(),
        int(data[CONF_PORT]),
        str(data[CONF_USERNAME]),
        str(data[CONF_PASSWORD]),
        tz=dt_util.get_default_time_zone(),
    )
    await api.login()
    try:
        return await api.get_info()
    finally:
        await api.logout()


async def _errors_for(hass: HomeAssistant, data: Mapping[str, Any]) -> tuple[DsmInfo | None, str]:
    """Validate and return (info, "") or (None, error key)."""
    try:
        info = await validate(hass, data)
    except SynologyAuthError as err:
        return None, err.reason
    except SynologyConnectionError as err:
        if isinstance(err.__cause__, aiohttp.ClientSSLError):
            return None, "ssl_error"
        return None, "cannot_connect"
    except Exception:
        _LOGGER.exception("Unexpected error while validating the NAS")
        return None, "unknown"
    if not info.serial:
        return None, "no_serial"
    return info, ""


class SynologyBackupConfigFlow(ConfigFlow, domain=DOMAIN):
    """One config entry per NAS."""

    VERSION = 1

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: SynologyBackupConfigEntry) -> OptionsFlow:
        """Return the options flow."""
        return SynologyBackupOptionsFlow()

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Ask for host and credentials."""
        errors: dict[str, str] = {}
        if user_input is not None:
            user_input[CONF_HOST] = str(user_input[CONF_HOST]).strip()
            info, error = await _errors_for(self.hass, user_input)
            if info is not None:
                await self.async_set_unique_id(info.serial)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(title=info.model, data=user_input)
            errors["base"] = error
        return self.async_show_form(
            step_id="user",
            data_schema=_user_schema(user_input or {}),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: Mapping[str, Any]) -> ConfigFlowResult:
        """Start reauthentication after the NAS refused the login."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Ask for user name and password again."""
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            data = {**entry.data, **user_input}
            info, error = await _errors_for(self.hass, data)
            if info is not None:
                await self.async_set_unique_id(info.serial)
                self._abort_if_unique_id_mismatch(reason="wrong_nas")
                return self.async_update_reload_and_abort(entry, data_updates=user_input)
            errors["base"] = error
        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        vol.Secret(CONF_USERNAME), default=entry.data.get(CONF_USERNAME, "")
                    ): str,
                    vol.Required(vol.Secret(CONF_PASSWORD)): PASSWORD_SELECTOR,
                }
            ),
            description_placeholders={"host": str(entry.data.get(CONF_HOST))},
            errors=errors,
        )


class SynologyBackupOptionsFlow(OptionsFlow):
    """Polling interval, staleness threshold and scheduler sensors."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        """Show the options."""
        if user_input is not None:
            return self.async_create_entry(
                data={
                    CONF_SCAN_INTERVAL_MINUTES: int(user_input[CONF_SCAN_INTERVAL_MINUTES]),
                    CONF_STALE_HOURS: int(user_input[CONF_STALE_HOURS]),
                    CONF_SCHEDULED_TASKS: bool(user_input[CONF_SCHEDULED_TASKS]),
                }
            )
        options = self.config_entry.options
        return self.async_show_form(
            step_id="init",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_SCAN_INTERVAL_MINUTES,
                        default=options.get(
                            CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES
                        ),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_SCAN_INTERVAL_MINUTES,
                            max=MAX_SCAN_INTERVAL_MINUTES,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="min",
                        )
                    ),
                    vol.Required(
                        CONF_STALE_HOURS,
                        default=options.get(CONF_STALE_HOURS, DEFAULT_STALE_HOURS),
                    ): NumberSelector(
                        NumberSelectorConfig(
                            min=MIN_STALE_HOURS,
                            max=MAX_STALE_HOURS,
                            step=1,
                            mode=NumberSelectorMode.BOX,
                            unit_of_measurement="h",
                        )
                    ),
                    vol.Required(
                        CONF_SCHEDULED_TASKS,
                        default=options.get(CONF_SCHEDULED_TASKS, DEFAULT_SCHEDULED_TASKS),
                    ): bool,
                }
            ),
        )
