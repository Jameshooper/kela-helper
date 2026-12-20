"""The Kela page in the Home Assistant sidebar.

Built the same way as the Koti page: a front-end panel that runs inside Home Assistant's own
page with the normal login. It is handed only the add-on's slug, and asks the Supervisor for
that add-on's ingress page, the way Home Assistant opens an add-on's page itself. Ingress needs
an admin, so the page is for admins only. On a phone, open /kela_static/app.html and use Share,
Add to Home Screen.
"""

from __future__ import annotations

import re
from pathlib import Path

from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.loader import async_get_integration

from .const import COMPONENT, CONF_ADDON, DEFAULT_ADDON, DOMAIN, PANEL_ICON, PANEL_PATH, PANEL_TITLE, SLUG_RE, STATIC_URL

WWW = Path(__file__).parent / "www"
_STATIC_DONE = f"{DOMAIN}_static_path"
_LAUNCH_URL = f"{DOMAIN}_launch_url"


def addon_slug(entry: ConfigEntry) -> str:
    """The chosen add-on: the options win over the first setup; anything malformed falls back."""
    slug = entry.options.get(CONF_ADDON) or entry.data.get(CONF_ADDON)
    return slug if isinstance(slug, str) and re.fullmatch(SLUG_RE, slug) else DEFAULT_ADDON


def _available(hass: HomeAssistant) -> bool:
    """Whether the front end can show a panel (it is absent on a bare Home Assistant)."""
    return getattr(hass, "http", None) is not None and "frontend" in hass.config.components


async def async_register_panel(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Add the sidebar panel and the home-screen launcher script."""
    async_remove_panel(hass)
    if not _available(hass):
        return
    from homeassistant.components import frontend, panel_custom

    if not hass.data.get(_STATIC_DONE):
        await hass.http.async_register_static_paths([StaticPathConfig(STATIC_URL, str(WWW), False)])
        hass.data[_STATIC_DONE] = True
    version = (await async_get_integration(hass, DOMAIN)).version
    await panel_custom.async_register_panel(
        hass,
        webcomponent_name=COMPONENT,
        frontend_url_path=PANEL_PATH,
        module_url=f"{STATIC_URL}/kela-panel.js?v={version}",
        sidebar_title=PANEL_TITLE,
        sidebar_icon=PANEL_ICON,
        require_admin=True,
        config={"addon": addon_slug(entry)},
    )
    hass.data[_LAUNCH_URL] = f"{STATIC_URL}/app-launch.js?v={version}"
    frontend.add_extra_js_url(hass, hass.data[_LAUNCH_URL])


def async_remove_panel(hass: HomeAssistant) -> None:
    """Take the sidebar panel away (nothing happens if it is not there)."""
    if not _available(hass):
        return
    from homeassistant.components import frontend

    if PANEL_PATH in hass.data.get(frontend.DATA_PANELS, {}):
        frontend.async_remove_panel(hass, PANEL_PATH)
    if url := hass.data.pop(_LAUNCH_URL, None):
        frontend.remove_extra_js_url(hass, url)
