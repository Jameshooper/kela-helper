"""Config and options flow: which add-on the Kela page opens."""

from __future__ import annotations

import re
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import ConfigEntry, ConfigFlow, ConfigFlowResult, OptionsFlow
from homeassistant.core import HomeAssistant, callback

from .const import ADDON_SUFFIX, CONF_ADDON, DEFAULT_ADDON, DOMAIN, SLUG_RE

try:  # Home Assistant OS and Supervised have the Supervisor; a bare Home Assistant does not
    from homeassistant.components.hassio import get_addons_info
except ImportError:  # pragma: no cover
    get_addons_info = None


def found_addon(hass: HomeAssistant) -> str:
    """The installed Kela helper add-on's slug (e.g. local_kela_helper), else the usual local one."""
    try:
        addons = get_addons_info(hass) or {} if get_addons_info else {}
    except Exception:  # noqa: BLE001 - no Supervisor, or not loaded yet
        addons = {}
    return next((s for s in sorted(addons) if s.endswith(ADDON_SUFFIX)), DEFAULT_ADDON)


def _schema(default: str) -> vol.Schema:
    return vol.Schema({vol.Required(CONF_ADDON, default=default): str})


def _check(user_input: dict[str, Any]) -> dict[str, str]:
    return {} if re.fullmatch(SLUG_RE, user_input.get(CONF_ADDON, "")) else {CONF_ADDON: "bad_slug"}


class KelaConfigFlow(ConfigFlow, domain=DOMAIN):
    """Set up the Kela page."""

    VERSION = 1

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check(user_input)
            if not errors:
                return self.async_create_entry(title="Kela helper", data={CONF_ADDON: user_input[CONF_ADDON]})
        default = user_input[CONF_ADDON] if user_input else found_addon(self.hass)
        return self.async_show_form(step_id="user", data_schema=_schema(default), errors=errors)

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        return KelaOptionsFlow()


class KelaOptionsFlow(OptionsFlow):
    """Change the add-on the page opens."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            errors = _check(user_input)
            if not errors:
                return self.async_create_entry(data={CONF_ADDON: user_input[CONF_ADDON]})
        current = self.config_entry.options.get(CONF_ADDON) or self.config_entry.data.get(CONF_ADDON, DEFAULT_ADDON)
        return self.async_show_form(step_id="init", data_schema=_schema(user_input[CONF_ADDON] if user_input else current),
                                    errors=errors)
