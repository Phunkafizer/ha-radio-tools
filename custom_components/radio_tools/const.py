"""Constants for the Radio Tools integration."""

DOMAIN = "radio_tools"
VERSION = "0.4.1"

PANEL_URL_PATH = "radio-tools"
PANEL_WEBCOMPONENT_NAME = "radio-tools-panel"
STATIC_URL_PATH = f"/{DOMAIN}/frontend"
MODULE_URL = f"{STATIC_URL_PATH}/radio-tools-panel.js?v={VERSION}"

CONF_SIDEBAR_TITLE = "sidebar_title"
CONF_SIDEBAR_ICON = "sidebar_icon"
CONF_REQUIRE_ADMIN = "require_admin"

DEFAULT_SIDEBAR_TITLE = "Radio Tools"
DEFAULT_SIDEBAR_ICON = "mdi:radio-tower"
DEFAULT_REQUIRE_ADMIN = False
