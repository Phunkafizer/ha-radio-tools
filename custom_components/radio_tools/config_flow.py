"""Config flow for the Radio Tools integration."""

from __future__ import annotations

from typing import Any

import voluptuous as vol

from homeassistant.config_entries import (
    ConfigEntry,
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.core import callback

from .const import (
    CONF_REQUIRE_ADMIN,
    CONF_SIDEBAR_ICON,
    CONF_SIDEBAR_TITLE,
    DEFAULT_REQUIRE_ADMIN,
    DEFAULT_SIDEBAR_ICON,
    DEFAULT_SIDEBAR_TITLE,
    DOMAIN,
)


def _panel_options_schema(defaults: dict[str, Any] | None = None) -> vol.Schema:
    """Build the config/options schema for the Radio Tools panel."""
    values = defaults or {}
    return vol.Schema(
        {
            vol.Optional(
                CONF_SIDEBAR_TITLE,
                default=values.get(CONF_SIDEBAR_TITLE, DEFAULT_SIDEBAR_TITLE),
            ): str,
            vol.Optional(
                CONF_SIDEBAR_ICON,
                default=values.get(CONF_SIDEBAR_ICON, DEFAULT_SIDEBAR_ICON),
            ): str,
            vol.Optional(
                CONF_REQUIRE_ADMIN,
                default=values.get(CONF_REQUIRE_ADMIN, DEFAULT_REQUIRE_ADMIN),
            ): bool,
        }
    )


class RadioToolsConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for Radio Tools."""

    VERSION = 1

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial user step."""
        await self.async_set_unique_id(DOMAIN)
        self._abort_if_unique_id_configured()

        if user_input is not None:
            title = (
                str(user_input.get(CONF_SIDEBAR_TITLE, DEFAULT_SIDEBAR_TITLE)).strip()
                or DEFAULT_SIDEBAR_TITLE
            )
            return self.async_create_entry(
                title=title,
                data={
                    CONF_SIDEBAR_TITLE: title,
                    CONF_SIDEBAR_ICON: (
                        str(
                            user_input.get(CONF_SIDEBAR_ICON, DEFAULT_SIDEBAR_ICON)
                        ).strip()
                        or DEFAULT_SIDEBAR_ICON
                    ),
                    CONF_REQUIRE_ADMIN: bool(
                        user_input.get(CONF_REQUIRE_ADMIN, DEFAULT_REQUIRE_ADMIN)
                    ),
                },
            )

        return self.async_show_form(
            step_id="user",
            data_schema=_panel_options_schema(),
        )

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry) -> OptionsFlow:
        """Return the options flow handler."""
        return RadioToolsOptionsFlow(config_entry)


class RadioToolsOptionsFlow(OptionsFlow):
    """Handle options flow for Radio Tools."""

    def __init__(self, config_entry: ConfigEntry) -> None:
        """Initialize the options flow."""
        self._config_entry = config_entry

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Manage the Radio Tools panel options."""
        if user_input is not None:
            title = (
                str(user_input.get(CONF_SIDEBAR_TITLE, DEFAULT_SIDEBAR_TITLE)).strip()
                or DEFAULT_SIDEBAR_TITLE
            )
            icon = (
                str(user_input.get(CONF_SIDEBAR_ICON, DEFAULT_SIDEBAR_ICON)).strip()
                or DEFAULT_SIDEBAR_ICON
            )
            return self.async_create_entry(
                title="",
                data={
                    CONF_SIDEBAR_TITLE: title,
                    CONF_SIDEBAR_ICON: icon,
                    CONF_REQUIRE_ADMIN: bool(
                        user_input.get(CONF_REQUIRE_ADMIN, DEFAULT_REQUIRE_ADMIN)
                    ),
                },
            )

        current = {**self._config_entry.data, **self._config_entry.options}
        return self.async_show_form(
            step_id="init",
            data_schema=_panel_options_schema(current),
        )
