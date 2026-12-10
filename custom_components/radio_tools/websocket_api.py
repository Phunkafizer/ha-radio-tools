"""WebSocket API for the Radio Tools panel."""

from __future__ import annotations

import logging
from typing import Any

from rf_protocols import ModulationType
import voluptuous as vol

from homeassistant.components import websocket_api
from homeassistant.components.radio_frequency import (
    DATA_COMPONENT as RF_DATA_COMPONENT,
    RadioFrequencyReceivedSignal,
    RadioFrequencyReceiverEntity,
    RadioFrequencyTransmitterEntity,
    async_send_command,
    async_subscribe_receiver,
)
from homeassistant.const import STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.util import dt as dt_util

from .const import DOMAIN
from .protocols import build_command, get_protocol_schemas

_LOGGER = logging.getLogger(__name__)

_MAX_PREVIEW_TIMINGS = 512


@callback
def async_register_websocket_commands(hass: HomeAssistant) -> None:
    """Register Radio Tools WebSocket commands."""
    websocket_api.async_register_command(hass, ws_get_info)
    websocket_api.async_register_command(hass, ws_preview_command)
    websocket_api.async_register_command(hass, ws_send_command)
    websocket_api.async_register_command(hass, ws_create_switch)
    websocket_api.async_register_command(hass, ws_delete_switch)
    websocket_api.async_register_command(hass, ws_create_light)
    websocket_api.async_register_command(hass, ws_delete_light)
    websocket_api.async_register_command(hass, ws_create_button)
    websocket_api.async_register_command(hass, ws_delete_button)
    websocket_api.async_register_command(hass, ws_subscribe_rx)


def _list_rf_entities(
    hass: HomeAssistant,
    entity_cls: type[RadioFrequencyTransmitterEntity | RadioFrequencyReceiverEntity],
) -> list[dict[str, Any]]:
    """Return metadata for registered RF transmitter or receiver entities."""
    component = hass.data.get(RF_DATA_COMPONENT)
    if component is None:
        return []

    ent_reg = er.async_get(hass)
    items: list[dict[str, Any]] = []

    for entity in component.entities:
        if not isinstance(entity, entity_cls):
            continue

        reg_entry = ent_reg.async_get(entity.entity_id)
        state = hass.states.get(entity.entity_id)
        friendly_name = (
            state.attributes.get("friendly_name")
            if state is not None
            else None
        ) or entity.name or entity.entity_id
        available = state is not None and state.state != STATE_UNAVAILABLE

        items.append(
            {
                "entity_id": entity.entity_id,
                "name": str(friendly_name),
                "available": available,
                "device_id": reg_entry.device_id if reg_entry else None,
                "supported_frequency_ranges": [
                    [int(low), int(high)]
                    for low, high in entity.supported_frequency_ranges
                ],
                "supported_modulations": [
                    mod.value
                    for mod in ModulationType
                    if entity.supports_modulation(mod)
                ],
            }
        )

    items.sort(key=lambda item: item["name"].lower())
    return items


def _list_transmitters(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Return metadata for all registered RF transmitter entities."""
    return _list_rf_entities(hass, RadioFrequencyTransmitterEntity)


def _list_receivers(hass: HomeAssistant) -> list[dict[str, Any]]:
    """Return metadata for all registered RF receiver entities."""
    return _list_rf_entities(hass, RadioFrequencyReceiverEntity)


def _serialize_command_result(
    command: Any, summary: dict[str, Any]
) -> dict[str, Any]:
    """Build a JSON-serializable summary + timings payload for a command."""
    timings = command.get_raw_timings()
    truncated = len(timings) > _MAX_PREVIEW_TIMINGS
    return {
        "command_repr": repr(command),
        "frequency": command.frequency,
        "modulation": getattr(command.modulation, "value", str(command.modulation)),
        "repeat_count": command.repeat_count,
        "timings_count": len(timings),
        "timings": timings[:_MAX_PREVIEW_TIMINGS],
        "timings_truncated": truncated,
        "summary": summary,
    }


@websocket_api.websocket_command({vol.Required("type"): "radio_tools/info"})
@callback
def ws_get_info(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Return available protocols, RF entities, and created switches/buttons."""
    domain_data = hass.data.get(DOMAIN, {})
    switch_manager = domain_data.get("switch_manager")
    light_manager = domain_data.get("light_manager")
    button_manager = domain_data.get("button_manager")
    switches = switch_manager.list_switches() if switch_manager is not None else []
    lights = light_manager.list_lights() if light_manager is not None else []
    buttons = button_manager.list_buttons() if button_manager is not None else []
    connection.send_result(
        msg["id"],
        {
            "protocols": get_protocol_schemas(),
            "transmitters": _list_transmitters(hass),
            "receivers": _list_receivers(hass),
            "switches": switches,
            "lights": lights,
            "buttons": buttons,
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "radio_tools/preview",
        vol.Required("protocol"): str,
        vol.Optional("params", default={}): dict,
    }
)
@callback
def ws_preview_command(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Build and preview an RF command without transmitting it."""
    try:
        result = build_command(msg["protocol"], msg["params"])
        payload = _serialize_command_result(result.command, result.summary)
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_params", str(err))
        return

    connection.send_result(msg["id"], payload)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "radio_tools/send",
        vol.Required("transmitter_entity_id"): str,
        vol.Required("protocol"): str,
        vol.Optional("params", default={}): dict,
    }
)
@websocket_api.async_response
async def ws_send_command(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Build an RF command via rf-protocols and transmit it via an RF transmitter."""
    transmitter_entity_id: str = msg["transmitter_entity_id"]
    protocol_id: str = msg["protocol"]
    params: dict[str, Any] = msg["params"]

    try:
        result = build_command(protocol_id, params)
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_params", str(err))
        return

    _LOGGER.debug(
        "Sending %s via %s: %s",
        protocol_id,
        transmitter_entity_id,
        result.command,
    )

    try:
        await async_send_command(
            hass,
            transmitter_entity_id,
            result.command,
            context=connection.context(msg),
        )
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "send_failed", str(err))
        return
    except Exception as err:  # noqa: BLE001
        _LOGGER.exception("Unexpected error transmitting RF command")
        connection.send_error(msg["id"], "send_failed", str(err))
        return

    payload = _serialize_command_result(result.command, result.summary)
    payload["sent"] = True
    payload["transmitter_entity_id"] = transmitter_entity_id
    connection.send_result(msg["id"], payload)


@websocket_api.websocket_command(
    {
        vol.Required("type"): "radio_tools/create_switch",
        vol.Required("name"): str,
        vol.Required("transmitter_entity_id"): str,
        vol.Required("protocol"): str,
        vol.Optional("params", default={}): dict,
    }
)
@websocket_api.async_response
async def ws_create_switch(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Create a persistent Home Assistant switch entity for an RF protocol."""
    manager = hass.data.get(DOMAIN, {}).get("switch_manager")
    if manager is None:
        connection.send_error(
            msg["id"], "not_ready", "Radio Tools switch manager is not initialized"
        )
        return

    try:
        created = await manager.async_create_switch(
            name=msg["name"],
            protocol=msg["protocol"],
            transmitter_entity_id=msg["transmitter_entity_id"],
            params=msg["params"],
        )
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_params", str(err))
        return
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "create_failed", str(err))
        return

    connection.send_result(
        msg["id"],
        {
            "switch": created,
            "switches": manager.list_switches(),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "radio_tools/delete_switch",
        vol.Required("switch_id"): str,
    }
)
@websocket_api.async_response
async def ws_delete_switch(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Delete a previously created Radio Tools switch entity."""
    manager = hass.data.get(DOMAIN, {}).get("switch_manager")
    if manager is None:
        connection.send_error(
            msg["id"], "not_ready", "Radio Tools switch manager is not initialized"
        )
        return

    try:
        await manager.async_delete_switch(msg["switch_id"])
    except ValueError as err:
        connection.send_error(msg["id"], "not_found", str(err))
        return
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "delete_failed", str(err))
        return

    connection.send_result(
        msg["id"],
        {
            "deleted": msg["switch_id"],
            "switches": manager.list_switches(),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "radio_tools/create_light",
        vol.Required("name"): str,
        vol.Required("transmitter_entity_id"): str,
        vol.Required("protocol"): str,
        vol.Optional("params", default={}): dict,
        vol.Optional("dimmable"): bool,
    }
)
@websocket_api.async_response
async def ws_create_light(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Create a persistent Home Assistant light entity for an RF protocol."""
    manager = hass.data.get(DOMAIN, {}).get("light_manager")
    if manager is None:
        connection.send_error(
            msg["id"], "not_ready", "Radio Tools light manager is not initialized"
        )
        return

    try:
        created = await manager.async_create_light(
            name=msg["name"],
            protocol=msg["protocol"],
            transmitter_entity_id=msg["transmitter_entity_id"],
            params=msg["params"],
            dimmable=msg.get("dimmable"),
        )
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_params", str(err))
        return
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "create_failed", str(err))
        return

    connection.send_result(
        msg["id"],
        {
            "light": created,
            "lights": manager.list_lights(),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "radio_tools/delete_light",
        vol.Required("light_id"): str,
    }
)
@websocket_api.async_response
async def ws_delete_light(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Delete a previously created Radio Tools light entity."""
    manager = hass.data.get(DOMAIN, {}).get("light_manager")
    if manager is None:
        connection.send_error(
            msg["id"], "not_ready", "Radio Tools light manager is not initialized"
        )
        return

    try:
        await manager.async_delete_light(msg["light_id"])
    except ValueError as err:
        connection.send_error(msg["id"], "not_found", str(err))
        return
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "delete_failed", str(err))
        return

    connection.send_result(
        msg["id"],
        {
            "deleted": msg["light_id"],
            "lights": manager.list_lights(),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "radio_tools/create_button",
        vol.Required("name"): str,
        vol.Required("transmitter_entity_id"): str,
        vol.Required("protocol"): str,
        vol.Optional("params", default={}): dict,
    }
)
@websocket_api.async_response
async def ws_create_button(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Create a persistent Home Assistant button entity for an RF command."""
    manager = hass.data.get(DOMAIN, {}).get("button_manager")
    if manager is None:
        connection.send_error(
            msg["id"], "not_ready", "Radio Tools button manager is not initialized"
        )
        return

    try:
        created = await manager.async_create_button(
            name=msg["name"],
            protocol=msg["protocol"],
            transmitter_entity_id=msg["transmitter_entity_id"],
            params=msg["params"],
        )
    except ValueError as err:
        connection.send_error(msg["id"], "invalid_params", str(err))
        return
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "create_failed", str(err))
        return

    connection.send_result(
        msg["id"],
        {
            "button": created,
            "buttons": manager.list_buttons(),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "radio_tools/delete_button",
        vol.Required("button_id"): str,
    }
)
@websocket_api.async_response
async def ws_delete_button(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Delete a previously created Radio Tools button entity."""
    manager = hass.data.get(DOMAIN, {}).get("button_manager")
    if manager is None:
        connection.send_error(
            msg["id"], "not_ready", "Radio Tools button manager is not initialized"
        )
        return

    try:
        await manager.async_delete_button(msg["button_id"])
    except ValueError as err:
        connection.send_error(msg["id"], "not_found", str(err))
        return
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "delete_failed", str(err))
        return

    connection.send_result(
        msg["id"],
        {
            "deleted": msg["button_id"],
            "buttons": manager.list_buttons(),
        },
    )


@websocket_api.websocket_command(
    {
        vol.Required("type"): "radio_tools/subscribe_rx",
        vol.Required("receiver_entity_id"): str,
    }
)
@callback
def ws_subscribe_rx(
    hass: HomeAssistant,
    connection: websocket_api.ActiveConnection,
    msg: dict[str, Any],
) -> None:
    """Subscribe to live received RF signals from a receiver entity."""
    receiver_entity_id: str = msg["receiver_entity_id"]

    @callback
    def _on_signal(signal: RadioFrequencyReceivedSignal) -> bool:
        timings = list(signal.timings)
        truncated = len(timings) > _MAX_PREVIEW_TIMINGS
        total_duration_us = sum(abs(int(t)) for t in timings)
        connection.send_event(
            msg["id"],
            {
                "timestamp": dt_util.utcnow().isoformat(timespec="milliseconds"),
                "receiver_entity_id": receiver_entity_id,
                "frequency": signal.frequency,
                "modulation": getattr(
                    signal.modulation, "value", str(signal.modulation)
                ),
                "timings_count": len(timings),
                "timings": timings[:_MAX_PREVIEW_TIMINGS],
                "timings_truncated": truncated,
                "total_duration_us": total_duration_us,
            },
        )
        return False

    try:
        unsub = async_subscribe_receiver(hass, receiver_entity_id, _on_signal)
    except HomeAssistantError as err:
        connection.send_error(msg["id"], "subscribe_failed", str(err))
        return

    connection.subscriptions[msg["id"]] = unsub
    connection.send_result(msg["id"])
