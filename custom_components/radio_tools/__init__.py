"""The Radio Tools integration."""

from __future__ import annotations

from pathlib import Path

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.typing import ConfigType

from .button import RadioToolsButtonManager
from .const import (
    CONF_REQUIRE_ADMIN,
    CONF_SIDEBAR_ICON,
    CONF_SIDEBAR_TITLE,
    DEFAULT_REQUIRE_ADMIN,
    DEFAULT_SIDEBAR_ICON,
    DEFAULT_SIDEBAR_TITLE,
    DOMAIN,
    MODULE_URL,
    PANEL_URL_PATH,
    PANEL_WEBCOMPONENT_NAME,
    STATIC_URL_PATH,
)
from .light import RadioToolsLightManager
from .switch import RadioToolsSwitchManager
from .websocket_api import async_register_websocket_commands

CONFIG_SCHEMA = cv.empty_config_schema(DOMAIN)
PLATFORMS: list[Platform] = [Platform.SWITCH, Platform.LIGHT, Platform.BUTTON]

_KEY_SHARED_REGISTERED = "shared_registered"
_KEY_PANEL_REGISTERED = "panel_registered"
_KEY_SWITCH_MANAGER = "switch_manager"
_KEY_LIGHT_MANAGER = "light_manager"
_KEY_BUTTON_MANAGER = "button_manager"


async def _async_ensure_shared_setup(hass: HomeAssistant) -> None:
    """Register static frontend assets, entity managers, and WebSocket commands once."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if _KEY_SWITCH_MANAGER not in domain_data:
        switch_manager = RadioToolsSwitchManager(hass)
        await switch_manager.async_load()
        domain_data[_KEY_SWITCH_MANAGER] = switch_manager

    if _KEY_LIGHT_MANAGER not in domain_data:
        light_manager = RadioToolsLightManager(hass)
        await light_manager.async_load()
        domain_data[_KEY_LIGHT_MANAGER] = light_manager

    if _KEY_BUTTON_MANAGER not in domain_data:
        button_manager = RadioToolsButtonManager(hass)
        await button_manager.async_load()
        domain_data[_KEY_BUTTON_MANAGER] = button_manager

    if domain_data.get(_KEY_SHARED_REGISTERED):
        return

    frontend_dir = Path(__file__).parent / "frontend"
    await hass.http.async_register_static_paths(
        [
            StaticPathConfig(
                url_path=STATIC_URL_PATH,
                path=str(frontend_dir),
                cache_headers=False,
            )
        ]
    )
    async_register_websocket_commands(hass)
    domain_data[_KEY_SHARED_REGISTERED] = True


async def _async_register_panel(
    hass: HomeAssistant,
    *,
    sidebar_title: str,
    sidebar_icon: str,
    require_admin: bool,
) -> None:
    """Register or replace the Radio Tools custom panel."""
    domain_data = hass.data.setdefault(DOMAIN, {})
    if domain_data.get(_KEY_PANEL_REGISTERED):
        frontend.async_remove_panel(hass, PANEL_URL_PATH)

    await panel_custom.async_register_panel(
        hass,
        frontend_url_path=PANEL_URL_PATH,
        webcomponent_name=PANEL_WEBCOMPONENT_NAME,
        sidebar_title=sidebar_title,
        sidebar_icon=sidebar_icon,
        module_url=MODULE_URL,
        require_admin=require_admin,
        embed_iframe=False,
    )
    domain_data[_KEY_PANEL_REGISTERED] = True


async def async_setup(hass: HomeAssistant, config: ConfigType) -> bool:
    """Set up Radio Tools from YAML configuration if present."""
    await _async_ensure_shared_setup(hass)
    if DOMAIN in config and not hass.config_entries.async_entries(DOMAIN):
        await _async_register_panel(
            hass,
            sidebar_title=DEFAULT_SIDEBAR_TITLE,
            sidebar_icon=DEFAULT_SIDEBAR_ICON,
            require_admin=DEFAULT_REQUIRE_ADMIN,
        )
    return True


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Radio Tools from a config entry."""
    await _async_ensure_shared_setup(hass)

    settings = {**entry.data, **entry.options}
    await _async_register_panel(
        hass,
        sidebar_title=str(settings.get(CONF_SIDEBAR_TITLE, DEFAULT_SIDEBAR_TITLE)),
        sidebar_icon=str(settings.get(CONF_SIDEBAR_ICON, DEFAULT_SIDEBAR_ICON)),
        require_admin=bool(settings.get(CONF_REQUIRE_ADMIN, DEFAULT_REQUIRE_ADMIN)),
    )

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


async def _async_update_listener(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Reload Radio Tools when panel options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a Radio Tools config entry."""
    unload_ok = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    domain_data = hass.data.get(DOMAIN, {})
    switch_manager: RadioToolsSwitchManager | None = domain_data.get(_KEY_SWITCH_MANAGER)
    if switch_manager is not None:
        switch_manager.detach_platform()
    light_manager: RadioToolsLightManager | None = domain_data.get(_KEY_LIGHT_MANAGER)
    if light_manager is not None:
        light_manager.detach_platform()
    button_manager: RadioToolsButtonManager | None = domain_data.get(_KEY_BUTTON_MANAGER)
    if button_manager is not None:
        button_manager.detach_platform()
    if domain_data.get(_KEY_PANEL_REGISTERED):
        frontend.async_remove_panel(hass, PANEL_URL_PATH)
        domain_data[_KEY_PANEL_REGISTERED] = False
    return unload_ok
