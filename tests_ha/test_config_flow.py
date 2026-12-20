"""Setting up: the add-on is found for you, and only a well-formed slug is accepted."""
from __future__ import annotations

from unittest.mock import patch

from homeassistant import config_entries
from homeassistant.data_entry_flow import FlowResultType

from custom_components.kela.const import CONF_ADDON, DOMAIN

FOUND = "custom_components.kela.config_flow.get_addons_info"


def default_of(result):
    schema = result["data_schema"].schema
    key = next(k for k in schema if k == CONF_ADDON)
    return key.default()


async def test_flow_defaults_to_found_addon(hass):
    with patch(FOUND, return_value={"a0_mosquitto": {}, "abc123_kela_helper": {}}):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert r["type"] is FlowResultType.FORM and default_of(r) == "abc123_kela_helper"


async def test_flow_defaults_to_local_without_supervisor(hass):
    with patch(FOUND, side_effect=RuntimeError("no supervisor")):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
    assert default_of(r) == "local_kela_helper"


async def test_flow_rejects_bad_slug(hass):
    with patch(FOUND, return_value={}):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_ADDON: "x;y"})
    assert r["type"] is FlowResultType.FORM and r["errors"] == {CONF_ADDON: "bad_slug"}


async def test_flow_creates_entry(hass):
    with patch(FOUND, return_value={}), patch("custom_components.kela.async_setup_entry", return_value=True):
        r = await hass.config_entries.flow.async_init(DOMAIN, context={"source": config_entries.SOURCE_USER})
        r = await hass.config_entries.flow.async_configure(r["flow_id"], {CONF_ADDON: "local_kela_helper"})
    assert r["type"] is FlowResultType.CREATE_ENTRY
    assert r["title"] == "Kela helper" and r["data"] == {CONF_ADDON: "local_kela_helper"}


async def test_options_change_addon(hass, entry):
    with patch("custom_components.kela.async_setup_entry", return_value=True):
        r = await hass.config_entries.options.async_init(entry.entry_id)
        assert default_of(r) == "local_kela_helper"
        r = await hass.config_entries.options.async_configure(r["flow_id"], {CONF_ADDON: "abc_kela_helper"})
    assert r["type"] is FlowResultType.CREATE_ENTRY and entry.options == {CONF_ADDON: "abc_kela_helper"}
