"""Switch platform and persistent entity manager for Radio Tools."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from typing import Any
import uuid

from homeassistant.components.radio_frequency import (
    RadioFrequencyTransmitterConsumerEntity,
)
from homeassistant.components.switch import SwitchEntity
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import STATE_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.restore_state import RestoreEntity
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .protocols import PROTOCOLS, build_command, build_switch_params

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = f"{DOMAIN}.switches"
STORAGE_VERSION = 1


@dataclass(slots=True)
class SwitchConfig:
    """Persisted definition of a Radio Tools switch entity."""

    id: str
    name: str
    protocol: str
    transmitter_entity_id: str
    on_params: dict[str, Any]
    off_params: dict[str, Any]
    summary: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible dict."""
        return {
            "id": self.id,
            "name": self.name,
            "protocol": self.protocol,
            "transmitter_entity_id": self.transmitter_entity_id,
            "on_params": self.on_params,
            "off_params": self.off_params,
            "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> SwitchConfig:
        """Deserialize from storage dict."""
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            protocol=str(data["protocol"]),
            transmitter_entity_id=str(data["transmitter_entity_id"]),
            on_params=dict(data.get("on_params", {})),
            off_params=dict(data.get("off_params", {})),
            summary=dict(data.get("summary", {})),
        )


class RadioToolsSwitchManager:
    """Manages dynamically created Radio Tools switch entities."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the switch manager."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._configs: dict[str, SwitchConfig] = {}
        self._entities: dict[str, RadioToolsSwitchEntity] = {}
        self._async_add_entities: AddConfigEntryEntitiesCallback | None = None
        self._entry: ConfigEntry | None = None
        self._loaded = False

    async def async_load(self) -> None:
        """Load persisted switch definitions from storage."""
        if self._loaded:
            return
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            for raw in stored.get("switches", []):
                try:
                    cfg = SwitchConfig.from_dict(raw)
                except (KeyError, TypeError, ValueError) as err:
                    _LOGGER.warning("Skipping invalid stored switch entry: %s", err)
                    continue
                self._configs[cfg.id] = cfg
        self._loaded = True

    async def _async_save(self) -> None:
        """Persist all switch definitions."""
        await self._store.async_save(
            {"switches": [cfg.as_dict() for cfg in self._configs.values()]}
        )

    async def async_register_platform(
        self,
        entry: ConfigEntry,
        async_add_entities: AddConfigEntryEntitiesCallback,
    ) -> None:
        """Bind the switch platform callback and create entities for stored configs."""
        await self.async_load()
        self._entry = entry
        self._async_add_entities = async_add_entities
        self._entities.clear()

        entities: list[RadioToolsSwitchEntity] = []
        for cfg in self._configs.values():
            entity = RadioToolsSwitchEntity(entry, cfg)
            self._entities[cfg.id] = entity
            entities.append(entity)

        if entities:
            async_add_entities(entities)

    def detach_platform(self) -> None:
        """Detach platform callback on config entry unload."""
        self._async_add_entities = None
        self._entry = None
        self._entities.clear()

    async def async_create_switch(
        self,
        *,
        name: str,
        protocol: str,
        transmitter_entity_id: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate, persist, and register a new switch entity."""
        await self.async_load()

        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Switch name must not be empty")

        if self._async_add_entities is None or self._entry is None:
            raise HomeAssistantError(
                "Radio Tools switch platform is not loaded. "
                "Please set up the Radio Tools integration via Settings -> Devices & Services."
            )

        on_params, off_params = build_switch_params(protocol, params)
        preview = build_command(protocol, on_params)
        summary = {
            k: v for k, v in preview.summary.items() if k not in ("state", "action")
        }

        cfg = SwitchConfig(
            id=uuid.uuid4().hex[:12],
            name=clean_name,
            protocol=protocol,
            transmitter_entity_id=transmitter_entity_id,
            on_params=on_params,
            off_params=off_params,
            summary=summary,
        )

        self._configs[cfg.id] = cfg
        await self._async_save()

        entity = RadioToolsSwitchEntity(self._entry, cfg)
        self._entities[cfg.id] = entity
        self._async_add_entities([entity])

        try:
            await asyncio.wait_for(entity.added_event.wait(), timeout=5.0)
        except TimeoutError:
            _LOGGER.debug("Timed out waiting for %s to finish registration", cfg.id)

        return self._serialize_switch(cfg)

    async def async_delete_switch(self, switch_id: str) -> None:
        """Delete a stored switch and remove its entity from Home Assistant."""
        await self.async_load()
        cfg = self._configs.pop(switch_id, None)
        if cfg is None:
            raise ValueError(f"Unknown switch id '{switch_id}'")

        await self._async_save()

        entity = self._entities.pop(switch_id, None)
        entity_id = entity.entity_id if entity is not None else None

        if entity is not None:
            await entity.async_remove(force_remove=True)

        ent_reg = er.async_get(self._hass)
        if entity_id is None:
            entity_id = ent_reg.async_get_entity_id(
                "switch", DOMAIN, f"{DOMAIN}_switch_{switch_id}"
            )
        if entity_id is not None and ent_reg.async_get(entity_id) is not None:
            ent_reg.async_remove(entity_id)

    def list_switches(self) -> list[dict[str, Any]]:
        """Return serialized info for all created switches."""
        return [self._serialize_switch(cfg) for cfg in self._configs.values()]

    def _serialize_switch(self, cfg: SwitchConfig) -> dict[str, Any]:
        entity = self._entities.get(cfg.id)
        entity_id = entity.entity_id if entity is not None else None
        if entity_id is None:
            ent_reg = er.async_get(self._hass)
            entity_id = ent_reg.async_get_entity_id(
                "switch", DOMAIN, f"{DOMAIN}_switch_{cfg.id}"
            )

        state_obj = self._hass.states.get(entity_id) if entity_id else None
        spec = PROTOCOLS.get(cfg.protocol)

        return {
            "id": cfg.id,
            "name": cfg.name,
            "entity_id": entity_id,
            "protocol": cfg.protocol,
            "protocol_name": spec.name if spec else cfg.protocol,
            "transmitter_entity_id": cfg.transmitter_entity_id,
            "summary": cfg.summary,
            "state": state_obj.state if state_obj is not None else None,
        }


class RadioToolsSwitchEntity(
    RadioFrequencyTransmitterConsumerEntity, RestoreEntity, SwitchEntity
):
    """RF switch entity created from the Radio Tools panel."""

    _attr_has_entity_name = False
    _attr_assumed_state = True

    def __init__(self, entry: ConfigEntry, cfg: SwitchConfig) -> None:
        """Initialize the Radio Tools switch entity."""
        self._cfg = cfg
        self._rf_transmitter_entity_id = cfg.transmitter_entity_id
        self._attr_unique_id = f"{DOMAIN}_switch_{cfg.id}"
        self._attr_name = cfg.name
        self._attr_is_on = False
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Radio Tools",
            manufacturer="Radio Tools",
            model="RF Virtual Switches",
            entry_type=DeviceEntryType.SERVICE,
        )
        self.added_event = asyncio.Event()

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Expose protocol metadata as entity attributes."""
        return {
            "protocol": self._cfg.protocol,
            "transmitter_entity_id": self._cfg.transmitter_entity_id,
            **self._cfg.summary,
        }

    async def async_added_to_hass(self) -> None:
        """Restore previous state and start tracking transmitter availability."""
        await super().async_added_to_hass()
        last_state = await self.async_get_last_state()
        if last_state is not None:
            self._attr_is_on = last_state.state == STATE_ON
            self.async_write_ha_state()
        self.added_event.set()

    async def async_turn_on(self, **kwargs: Any) -> None:
        """Build and transmit the ON RF command."""
        try:
            result = build_command(self._cfg.protocol, self._cfg.on_params)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        await self._send_command(result.command)
        self._attr_is_on = True
        self.async_write_ha_state()

    async def async_turn_off(self, **kwargs: Any) -> None:
        """Build and transmit the OFF RF command."""
        try:
            result = build_command(self._cfg.protocol, self._cfg.off_params)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err
        await self._send_command(result.command)
        self._attr_is_on = False
        self.async_write_ha_state()


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Radio Tools switch entities from a config entry."""
    manager: RadioToolsSwitchManager = hass.data[DOMAIN]["switch_manager"]
    await manager.async_register_platform(entry, async_add_entities)
