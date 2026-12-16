"""Place entities of multisplitter members under their multisplitter."""
from __future__ import annotations

from collections.abc import Callable, Iterable
from typing import Any

from homeassistant.core import HomeAssistant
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
