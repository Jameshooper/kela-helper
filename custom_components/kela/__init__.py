"""Kela helper: a sidebar page and home-screen app that open the Kela helper add-on inside Home Assistant."""

from __future__ import annotations

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .panel import async_register_panel, async_remove_panel


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Add the panel."""
    entry.async_on_unload(entry.add_update_listener(_async_options_updated))
    await async_register_panel(hass, entry)
    return True


async def _async_options_updated(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Apply a changed add-on choice without a reload."""
    await async_register_panel(hass, entry)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Take the panel away."""
    async_remove_panel(hass)
    return True
