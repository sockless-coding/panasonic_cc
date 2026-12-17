"""Sensor entities for Panasonic and Aquarea devices."""
from __future__ import annotations

from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant

from .subentries import with_multisplitters
from .panasonic.sensor import async_setup_entry as panasonic_setup
from .aquarea.sensor import async_setup_entry as aquarea_setup
from .hws.sensor import async_setup_entry as hws_setup


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    async_add_entities: Any,
) -> None:
    """Set up the sensor entities for Panasonic, Aquarea and HWS."""
    await panasonic_setup(
        hass, entry, with_multisplitters(hass, async_add_entities)
    )
    await aquarea_setup(hass, entry, async_add_entities)
    await hws_setup(hass, entry, async_add_entities)
