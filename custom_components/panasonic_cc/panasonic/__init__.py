"""Panasonic Comfort Cloud device setup and coordination."""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from aio_panasonic_comfort_cloud import ApiClient, PanasonicDeviceInfo
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from ..const import (
    CONF_DEVICE_FETCH_INTERVAL,
    CONF_ENABLE_DAILY_ENERGY_SENSOR,
    CONF_ENERGY_FETCH_INTERVAL,
    CONF_MULTISPLITTER_UNITS,
    MULTISPLITTER_SUBENTRIES,
    SUBENTRY_MULTISPLITTER,
    DEFAULT_DEVICE_FETCH_INTERVAL,
    DEFAULT_ENABLE_DAILY_ENERGY_SENSOR,
    DEFAULT_ENERGY_FETCH_INTERVAL,
    DOMAIN,
    MANUFACTURER,
)
from .const import DATA_COORDINATORS, ENERGY_COORDINATORS, WEEKLY_TIMER_COORDINATORS
from .coordinator import (
    PanasonicDeviceCoordinator,
    PanasonicDeviceEnergyCoordinator,
    PanasonicOutdoorUnitEnergyCoordinator,
    PanasonicWeeklyTimerCoordinator,
)

_LOGGER = logging.getLogger(__name__)

# Platforms that the Panasonic slice provides
PLATFORMS = [
    "climate",
    "sensor",
    "switch",
    "button",
    "number",
    "select",
]


def build_outdoor_unit_groups(
    configured: list[tuple[str, str, list[str]]] | None,
    devices: list[PanasonicDeviceInfo],
) -> list[tuple[str, str, list[PanasonicDeviceInfo]]]:
    """Resolve the configured outdoor unit groups against the known devices.

    `configured` holds (subentry id, name, device ids) per multisplitter.
    Returns (subentry id, device name, members) per group; the device name always
    says Multisplitter; the subentry id is
    also the id of the outdoor unit device. Unknown device ids are
    ignored, a device belongs to the first group that lists it, and a group
    that is left with fewer than two members is dropped.
    """
    by_id = {device.id: device for device in devices}
    used: set[str] = set()
    groups: list[tuple[str, str, list[PanasonicDeviceInfo]]] = []
    for subentry_id, name, ids in configured or []:
        members = []
        for device_id in ids:
            if device_id in by_id and device_id not in used:
                used.add(device_id)
                members.append(by_id[device_id])
        if len(members) < 2:
            used.difference_update(member.id for member in members)
            continue
        device_name = name if "multisplitter" in name.lower() else f"{name} Multisplitter"
        groups.append((subentry_id, device_name, members))
    return groups


async def async_setup_panasonic(
    hass: HomeAssistant,
    entry: ConfigEntry,
    panasonic_api: ApiClient,
) -> tuple[list[PanasonicDeviceCoordinator], list[PanasonicDeviceEnergyCoordinator]]:
    """Set up Panasonic devices: build coordinators from the shared ApiClient session and register devices."""
    enable_daily_energy_sensor = entry.options.get(
        CONF_ENABLE_DAILY_ENERGY_SENSOR, DEFAULT_ENABLE_DAILY_ENERGY_SENSOR
    )

    # Merge data and options so coordinators can read fetch intervals from options
    config = {**entry.data, **entry.options}

    api = panasonic_api

    devices = api.get_devices()
    _LOGGER.info("Got %s Panasonic devices", len(devices))

    data_coordinators: list[PanasonicDeviceCoordinator] = []
    energy_coordinators: list[PanasonicDeviceEnergyCoordinator] = []

    outdoor_groups = build_outdoor_unit_groups(
        [
            (
                subentry.subentry_id,
                subentry.title,
                list(subentry.data.get(CONF_MULTISPLITTER_UNITS, [])),
            )
            for subentry in entry.subentries.values()
            if subentry.subentry_type == SUBENTRY_MULTISPLITTER
        ],
        devices,
    )
    grouped_ids = {member.id for _, _, members in outdoor_groups for member in members}
    # Which multisplitter a device belongs to, for the device registry and the
    # entity platforms
    subentry_by_device: dict[str, str] = {}
    for group_id, _, members in outdoor_groups:
        subentry_by_device[group_id] = group_id
        for member in members:
            subentry_by_device[member.id] = group_id
    hass.data[DOMAIN][MULTISPLITTER_SUBENTRIES] = subentry_by_device

    # Create all device coordinators first
    device_coordinators_uninitialized: list[tuple[PanasonicDeviceCoordinator, PanasonicDeviceInfo]] = []
    for device in devices:
        try:
            device_coordinator = PanasonicDeviceCoordinator(hass, config, api, device)
            device_coordinators_uninitialized.append((device_coordinator, device))
            if enable_daily_energy_sensor and device.id not in grouped_ids:
                energy_coordinators.append(
                    PanasonicDeviceEnergyCoordinator(hass, config, api, device)
                )
        except Exception as exc:
            _LOGGER.warning("Failed to create coordinator for device %s: %s", device.name, exc, exc_info=True)

    # One energy coordinator per shared outdoor unit, instead of one per member
    if enable_daily_energy_sensor:
        for group_id, group_name, members in outdoor_groups:
            energy_coordinators.append(
                PanasonicOutdoorUnitEnergyCoordinator(
                    hass, config, api, members[0], group_id, group_name
                )
            )

    # Refresh all device coordinators in parallel
    async def _init_device(coordinator: PanasonicDeviceCoordinator, device_info: PanasonicDeviceInfo) -> None:
        try:
            await coordinator.async_config_entry_first_refresh()
            data_coordinators.append(coordinator)
        except Exception as exc:
            _LOGGER.warning("Failed to setup device %s: %s", device_info.name, exc, exc_info=True)

    await asyncio.gather(
        *(_init_device(coordinator, device_info) for coordinator, device_info in device_coordinators_uninitialized),
        return_exceptions=True,
    )

    hass.data[DOMAIN][DATA_COORDINATORS] = data_coordinators
    hass.data[DOMAIN][ENERGY_COORDINATORS] = energy_coordinators

    # Register devices in device registry
    device_registry = dr.async_get(hass)
    via_outdoor_unit: dict[str, str] = {}
    if enable_daily_energy_sensor:
        # The outdoor unit devices come first so the indoor units can point to them
        for group_id, group_name, members in outdoor_groups:
            outdoor_device = device_registry.async_get_or_create(
                config_entry_id=entry.entry_id,
                config_subentry_id=group_id,
                identifiers={(DOMAIN, group_id)},
                name=group_name,
                manufacturer=MANUFACTURER,
                model=members[0].model,
                sw_version=api.app_version,
            )
            for member in members:
                via_outdoor_unit[member.id] = outdoor_device.id
    for coordinator in data_coordinators:
        device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            config_subentry_id=subentry_by_device.get(coordinator.device_id),
            identifiers={(DOMAIN, coordinator.device_id)},
            name=coordinator._device_info.name,
            manufacturer=MANUFACTURER,
            model=coordinator._device_info.model,
            sw_version=coordinator.api_client.app_version,
            via_device_id=via_outdoor_unit.get(coordinator.device_id),
        )

    # Refresh energy coordinators
    await asyncio.gather(
        *(data.async_config_entry_first_refresh() for data in energy_coordinators),
        return_exceptions=True,
    )

    # Weekly timers: no capability flag says which units have one, so only
    # keep the ones whose schedule could be read.
    weekly_timer_coordinators: list[PanasonicWeeklyTimerCoordinator] = []

    async def _init_weekly_timer(coordinator: PanasonicDeviceCoordinator) -> None:
        weekly_timer = PanasonicWeeklyTimerCoordinator(hass, config, api, coordinator._device_info)
        try:
            await weekly_timer.async_config_entry_first_refresh()
            weekly_timer_coordinators.append(weekly_timer)
        except Exception as exc:
            _LOGGER.debug("No weekly timer for device %s: %s", coordinator._device_info.name, exc)

    await asyncio.gather(
        *(_init_weekly_timer(coordinator) for coordinator in data_coordinators),
        return_exceptions=True,
    )
    hass.data[DOMAIN][WEEKLY_TIMER_COORDINATORS] = weekly_timer_coordinators

    return data_coordinators, energy_coordinators


async def async_setup_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    panasonic_api: ApiClient,
) -> bool:
    """Set up Panasonic from a config entry."""
    data_coordinators, energy_coordinators = await async_setup_panasonic(hass, entry, panasonic_api)

    if not data_coordinators:
        _LOGGER.error("Could not find any Panasonic Comfort Cloud Heat Pumps")
        return False

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    return True


async def async_unload_entry(
    hass: HomeAssistant,
    entry: ConfigEntry,
) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
