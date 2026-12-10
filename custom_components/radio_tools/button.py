"""Button platform and persistent entity manager for Radio Tools."""

from __future__ import annotations

import asyncio
from dataclasses import dataclass
import logging
from typing import Any
import uuid

from homeassistant.components.button import ButtonEntity
from homeassistant.components.radio_frequency import (
    RadioFrequencyTransmitterConsumerEntity,
)
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError
from homeassistant.helpers import entity_registry as er
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.storage import Store

from .const import DOMAIN
from .protocols import PROTOCOLS, build_command

_LOGGER = logging.getLogger(__name__)

STORAGE_KEY = f"{DOMAIN}.buttons"
STORAGE_VERSION = 1


@dataclass(slots=True)
class ButtonConfig:
    """Persisted definition of a Radio Tools button entity."""

    id: str
    name: str
    protocol: str
    transmitter_entity_id: str
    params: dict[str, Any]
    summary: dict[str, Any]

    def as_dict(self) -> dict[str, Any]:
        """Serialize to JSON-compatible dict."""
        return {
            "id": self.id,
            "name": self.name,
            "protocol": self.protocol,
            "transmitter_entity_id": self.transmitter_entity_id,
            "params": self.params,
            "summary": self.summary,
        }

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> ButtonConfig:
        """Deserialize from storage dict."""
        return cls(
            id=str(data["id"]),
            name=str(data["name"]),
            protocol=str(data["protocol"]),
            transmitter_entity_id=str(data["transmitter_entity_id"]),
            params=dict(data.get("params", {})),
            summary=dict(data.get("summary", {})),
        )


class RadioToolsButtonManager:
    """Manages dynamically created Radio Tools button entities."""

    def __init__(self, hass: HomeAssistant) -> None:
        """Initialize the button manager."""
        self._hass = hass
        self._store: Store[dict[str, Any]] = Store(hass, STORAGE_VERSION, STORAGE_KEY)
        self._configs: dict[str, ButtonConfig] = {}
        self._entities: dict[str, RadioToolsButtonEntity] = {}
        self._async_add_entities: AddConfigEntryEntitiesCallback | None = None
        self._entry: ConfigEntry | None = None
        self._loaded = False

    async def async_load(self) -> None:
        """Load persisted button definitions from storage."""
        if self._loaded:
            return
        stored = await self._store.async_load()
        if isinstance(stored, dict):
            for raw in stored.get("buttons", []):
                try:
                    cfg = ButtonConfig.from_dict(raw)
                except (KeyError, TypeError, ValueError) as err:
                    _LOGGER.warning("Skipping invalid stored button entry: %s", err)
                    continue
                self._configs[cfg.id] = cfg
        self._loaded = True

    async def async_save(self) -> None:
        """Persist all button definitions."""
        await self._store.async_save(
            {"buttons": [cfg.as_dict() for cfg in self._configs.values()]}
        )

    async def async_register_platform(
        self,
        entry: ConfigEntry,
        async_add_entities: AddConfigEntryEntitiesCallback,
    ) -> None:
        """Bind the button platform callback and create entities for stored configs."""
        await self.async_load()
        self._entry = entry
        self._async_add_entities = async_add_entities
        self._entities.clear()

        entities: list[RadioToolsButtonEntity] = []
        for cfg in self._configs.values():
            entity = RadioToolsButtonEntity(entry, cfg, self)
            self._entities[cfg.id] = entity
            entities.append(entity)

        if entities:
            async_add_entities(entities)

    def detach_platform(self) -> None:
        """Detach platform callback on config entry unload."""
        self._async_add_entities = None
        self._entry = None
        self._entities.clear()

    async def async_create_button(
        self,
        *,
        name: str,
        protocol: str,
        transmitter_entity_id: str,
        params: dict[str, Any],
    ) -> dict[str, Any]:
        """Validate, persist, and register a new button entity."""
        await self.async_load()

        clean_name = name.strip()
        if not clean_name:
            raise ValueError("Button name must not be empty")

        if self._async_add_entities is None or self._entry is None:
            raise HomeAssistantError(
                "Radio Tools button platform is not loaded. "
                "Please set up the Radio Tools integration via Settings -> Devices & Services."
            )

        preview = build_command(protocol, params)

        cfg = ButtonConfig(
            id=uuid.uuid4().hex[:12],
            name=clean_name,
            protocol=protocol,
            transmitter_entity_id=transmitter_entity_id,
            params=dict(params),
            summary=dict(preview.summary),
        )

        self._configs[cfg.id] = cfg
        await self.async_save()

        entity = RadioToolsButtonEntity(self._entry, cfg, self)
        self._entities[cfg.id] = entity
        self._async_add_entities([entity])

        try:
            await asyncio.wait_for(entity.added_event.wait(), timeout=5.0)
        except TimeoutError:
            _LOGGER.debug("Timed out waiting for %s to finish registration", cfg.id)

        return self._serialize_button(cfg)

    async def async_delete_button(self, button_id: str) -> None:
        """Delete a stored button and remove its entity from Home Assistant."""
        await self.async_load()
        cfg = self._configs.pop(button_id, None)
        if cfg is None:
            raise ValueError(f"Unknown button id '{button_id}'")

        await self.async_save()

        entity = self._entities.pop(button_id, None)
        entity_id = entity.entity_id if entity is not None else None

        if entity is not None:
            await entity.async_remove(force_remove=True)

        ent_reg = er.async_get(self._hass)
        if entity_id is None:
            entity_id = ent_reg.async_get_entity_id(
                "button", DOMAIN, f"{DOMAIN}_button_{button_id}"
            )
        if entity_id is not None and ent_reg.async_get(entity_id) is not None:
            ent_reg.async_remove(entity_id)

    def list_buttons(self) -> list[dict[str, Any]]:
        """Return serialized info for all created buttons."""
        return [self._serialize_button(cfg) for cfg in self._configs.values()]

    def _serialize_button(self, cfg: ButtonConfig) -> dict[str, Any]:
        entity = self._entities.get(cfg.id)
        entity_id = entity.entity_id if entity is not None else None
        if entity_id is None:
            ent_reg = er.async_get(self._hass)
            entity_id = ent_reg.async_get_entity_id(
                "button", DOMAIN, f"{DOMAIN}_button_{cfg.id}"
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


class RadioToolsButtonEntity(RadioFrequencyTransmitterConsumerEntity, ButtonEntity):
    """RF button entity created from the Radio Tools panel."""

    _attr_has_entity_name = False

    def __init__(
        self,
        entry: ConfigEntry,
        cfg: ButtonConfig,
        manager: RadioToolsButtonManager,
    ) -> None:
        """Initialize the Radio Tools button entity."""
        self._cfg = cfg
        self._manager = manager
        self._rf_transmitter_entity_id = cfg.transmitter_entity_id
        self._attr_unique_id = f"{DOMAIN}_button_{cfg.id}"
        self._attr_name = cfg.name
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, entry.entry_id)},
            name="Radio Tools",
            manufacturer="Radio Tools",
            model="RF Virtual Devices",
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
        """Start tracking transmitter availability."""
        await super().async_added_to_hass()
        self.added_event.set()

    async def async_press(self) -> None:
        """Build and transmit the RF command."""
        try:
            result = build_command(self._cfg.protocol, self._cfg.params)
        except ValueError as err:
            raise HomeAssistantError(str(err)) from err

        await self._send_command(result.command)

        # Auto-increment and persist Somfy RTS rolling code after successful send
        if self._cfg.protocol == "somfy_rts":
            try:
                cur = int(self._cfg.params.get("rolling_code", 0))
                next_code = (cur + 1) & 0xFFFF
                self._cfg.params["rolling_code"] = next_code
                self._cfg.summary["rolling_code"] = next_code
                await self._manager.async_save()
                self.async_write_ha_state()
            except (TypeError, ValueError):
                pass


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up Radio Tools button entities from a config entry."""
    manager: RadioToolsButtonManager = hass.data[DOMAIN]["button_manager"]
    await manager.async_register_platform(entry, async_add_entities)
