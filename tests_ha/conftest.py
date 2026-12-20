"""Shared fixtures: a Kela helper entry and a pretend front end that records the panel."""
from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.kela.const import CONF_ADDON, DOMAIN


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    yield


@pytest.fixture
def entry(hass):
    e = MockConfigEntry(domain=DOMAIN, title="Kela helper", data={CONF_ADDON: "local_kela_helper"})
    e.add_to_hass(hass)
    return e


@pytest.fixture
def frontend(hass):
    """Pretend the front end is loaded, and record what the panel asks of it."""
    hass.http = MagicMock()
    hass.http.async_register_static_paths = AsyncMock()
    hass.config.components.add("frontend")
    with (
        patch("homeassistant.components.panel_custom.async_register_panel", new=AsyncMock()) as add,
        patch("homeassistant.components.frontend.async_remove_panel") as remove,
        patch("homeassistant.components.frontend.add_extra_js_url") as add_js,
        patch("homeassistant.components.frontend.remove_extra_js_url") as remove_js,
    ):
        hass.data.setdefault("frontend_panels", {})
        yield add, remove, add_js, remove_js
