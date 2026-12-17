"""Place entities of multisplitter members under their multisplitter."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.entity import Entity

from .const import DOMAIN, MULTISPLITTER_SUBENTRIES


def with_multisplitters(
    hass: HomeAssistant, async_add_entities: Callable[..., Any]
) -> Callable[..., Any]:
    """Wrap async_add_entities so members show up under their multisplitter.

    Home Assistant lists a device under a config subentry only when its
    entities are added with that subentry. The subentry of a device is looked
    up from the device identifier.
    """

    def _add(new_entities: Iterable[Entity], update_before_add: bool = False) -> None:
        by_subentry = hass.data.get(DOMAIN, {}).get(MULTISPLITTER_SUBENTRIES, {})
        grouped: dict[str | None, list[Entity]] = {}
        for entity in new_entities:
            info = entity.device_info or {}
            subentry_id = next(
                (
                    by_subentry[identifier[1]]
                    for identifier in info.get("identifiers", ())
                    if identifier[0] == DOMAIN and identifier[1] in by_subentry
                ),
                None,
            )
            grouped.setdefault(subentry_id, []).append(entity)
        for subentry_id, entities in grouped.items():
            if subentry_id is None:
                async_add_entities(entities, update_before_add)
            else:
                async_add_entities(
                    entities, update_before_add, config_subentry_id=subentry_id
                )

    return _add


def register_device(
    registry: dr.DeviceRegistry,
    config_entry_id: str,
    subentry_id: str | None,
    **fields: Any,
) -> dr.DeviceEntry:
    """Create or update a device and keep it in the given subentry.

    Moving a device that exists is done with async_update_device, because
    passing another subentry to async_get_or_create is deprecated.
    """
    identifiers = fields["identifiers"]
    existing = None
    for identifier in identifiers:
        existing = registry.async_get_device_by_identifier(identifier, config_entry_id)
        if existing is not None:
            break
    if existing is None:
        return registry.async_get_or_create(
            config_entry_id=config_entry_id,
            config_subentry_id=subentry_id,
            **fields,
        )
    device = registry.async_get_or_create(config_entry_id=config_entry_id, **fields)
    if device.config_subentry_id != subentry_id:
        move_device(registry, device, config_entry_id, subentry_id)
        device = registry.async_get(device.id) or device
    return device


def move_device(
    registry: dr.DeviceRegistry,
    device: dr.DeviceEntry,
    config_entry_id: str,
    subentry_id: str | None,
) -> None:
    """Move an existing device to another subentry (or out of any).

    The entities move first: Home Assistant deletes the entities of a device
    whose subentry no longer matches theirs, and with them their names,
    areas and settings.
    """
    entity_registry = er.async_get(registry.hass)
    for entity in er.async_entries_for_device(
        entity_registry, device.id, include_disabled_entities=True
    ):
        entity_registry.async_update_entity(
            entity.entity_id, config_subentry_id=subentry_id
        )
    try:
        registry.async_update_device(device.id, new_config_subentry_id=subentry_id)
    except TypeError:
        # Home Assistant versions before the single-subentry device model
        registry.async_get_or_create(
            config_entry_id=config_entry_id,
            config_subentry_id=subentry_id,
            identifiers=device.identifiers,
        )
