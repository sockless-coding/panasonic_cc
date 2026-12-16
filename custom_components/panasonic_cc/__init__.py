"""Support for the Panasonic Comfort Cloud."""
from __future__ import annotations

import logging

from aio_panasonic_comfort_cloud import ApiClient
from aio_panasonic_comfort_cloud.exceptions import (
    AgreementNotAcceptedError,
    RequestError,
)
from aiohttp import ClientConnectionError
from homeassistant.components.persistent_notification import async_dismiss
from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.loader import async_get_integration

from .const import (
    CONF_MULTISPLITTER_UNITS,
    SUBENTRY_MULTISPLITTER,
    CONF_AUTO_POWER_ON,
    CONF_DEVICE_FETCH_INTERVAL,
    CONF_ENABLE_DAILY_ENERGY_SENSOR,
    CONF_ENERGY_FETCH_INTERVAL,
    CONF_FORCE_ENABLE_NANOE,
    CONF_FORCE_OUTSIDE_SENSOR,
    CONF_USE_PANASONIC_PRESET_NAMES,
    DEFAULT_AUTO_POWER_ON,
    DEFAULT_DEVICE_FETCH_INTERVAL,
    DEFAULT_ENABLE_DAILY_ENERGY_SENSOR,
    DEFAULT_ENERGY_FETCH_INTERVAL,
    DEFAULT_FORCE_ENABLE_NANOE,
    DEFAULT_FORCE_OUTSIDE_SENSOR,
    DEFAULT_USE_PANASONIC_PRESET_NAMES,
    DOMAIN,
    MANUFACTURER,
    NOTIFICATION_AUTH_EXPIRED,
    STARTUP,
    COMPONENT_TYPES,
)
from .token_storage import (
    async_migrate_legacy_token_file,
    async_remove_token_file,
    get_token_file,
)

_LOGGER = logging.getLogger(__name__)


def _is_connection_error(err: Exception) -> bool:
    """Return True if err is a network problem rather than an authentication one."""
    if isinstance(err, RequestError) and err.args:
        # The library wraps aiohttp errors from regular API calls in RequestError
        err = err.args[0]
    return isinstance(err, (ClientConnectionError, TimeoutError))


async def async_migrate_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Migrate a config entry."""
    _LOGGER.debug("Migrating config entry from version %s.%s", entry.version, entry.minor_version)

    if entry.version == 1:
        # VERSION 1 → 2: Data structure is compatible, no changes needed.
        new_data = {**entry.data}
        new_data.setdefault(CONF_FORCE_OUTSIDE_SENSOR, False)
        new_data.setdefault(CONF_FORCE_ENABLE_NANOE, DEFAULT_FORCE_ENABLE_NANOE)
        new_data.setdefault(
            CONF_ENABLE_DAILY_ENERGY_SENSOR, DEFAULT_ENABLE_DAILY_ENERGY_SENSOR
        )
        new_data.setdefault(
            CONF_DEVICE_FETCH_INTERVAL, DEFAULT_DEVICE_FETCH_INTERVAL
        )
        new_data.setdefault(
            CONF_ENERGY_FETCH_INTERVAL, DEFAULT_ENERGY_FETCH_INTERVAL
        )

        hass.config_entries.async_update_entry(
            entry,
            data=new_data,
            version=2,
            minor_version=1,
        )

    if entry.version <= 2:
        # VERSION 2 → 3: Move configurable settings from entry.data to entry.options.
        new_data = {
            CONF_USERNAME: entry.data[CONF_USERNAME],
            CONF_PASSWORD: entry.data[CONF_PASSWORD],
        }

        new_options = {
            CONF_FORCE_OUTSIDE_SENSOR: entry.options.get(
                CONF_FORCE_OUTSIDE_SENSOR,
                entry.data.get(CONF_FORCE_OUTSIDE_SENSOR, DEFAULT_FORCE_OUTSIDE_SENSOR),
            ),
            CONF_FORCE_ENABLE_NANOE: entry.options.get(
                CONF_FORCE_ENABLE_NANOE,
                entry.data.get(CONF_FORCE_ENABLE_NANOE, DEFAULT_FORCE_ENABLE_NANOE),
            ),
            CONF_ENABLE_DAILY_ENERGY_SENSOR: entry.options.get(
                CONF_ENABLE_DAILY_ENERGY_SENSOR,
                entry.data.get(CONF_ENABLE_DAILY_ENERGY_SENSOR, DEFAULT_ENABLE_DAILY_ENERGY_SENSOR),
            ),
            CONF_USE_PANASONIC_PRESET_NAMES: entry.options.get(
                CONF_USE_PANASONIC_PRESET_NAMES,
                entry.data.get(CONF_USE_PANASONIC_PRESET_NAMES, DEFAULT_USE_PANASONIC_PRESET_NAMES),
            ),
            CONF_DEVICE_FETCH_INTERVAL: entry.options.get(
                CONF_DEVICE_FETCH_INTERVAL,
                entry.data.get(CONF_DEVICE_FETCH_INTERVAL, DEFAULT_DEVICE_FETCH_INTERVAL),
            ),
            CONF_ENERGY_FETCH_INTERVAL: entry.options.get(
                CONF_ENERGY_FETCH_INTERVAL,
                entry.data.get(CONF_ENERGY_FETCH_INTERVAL, DEFAULT_ENERGY_FETCH_INTERVAL),
            ),
        }

        hass.config_entries.async_update_entry(
            entry,
            data=new_data,
            options=new_options,
            version=3,
            minor_version=1,
        )

    _LOGGER.debug("Successfully migrated config entry to version 3.1")
    return True


def _multisplitter_signature(entry: ConfigEntry) -> tuple[bool | None, list]:
    """Return what the multisplitters depend on, to see when it changes.

    That is the multisplitters themselves and, when there are any, whether the
    daily energy sensors are on.
    """
    groups = sorted(
        (subentry.title, sorted(subentry.data.get(CONF_MULTISPLITTER_UNITS, [])))
        for subentry in entry.subentries.values()
        if subentry.subentry_type == SUBENTRY_MULTISPLITTER
    )
    energy = entry.options.get(
        CONF_ENABLE_DAILY_ENERGY_SENSOR,
        entry.data.get(CONF_ENABLE_DAILY_ENERGY_SENSOR, DEFAULT_ENABLE_DAILY_ENERGY_SENSOR),
    )
    return (energy if groups else None, groups)


async def async_setup_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Set up Panasonic Comfort Cloud from a config entry."""
    hass.data.setdefault(DOMAIN, {})

    username = entry.data[CONF_USERNAME]
    password = entry.data[CONF_PASSWORD]

    auto_power_on = entry.options.get(CONF_AUTO_POWER_ON, DEFAULT_AUTO_POWER_ON)

    client = async_get_clientsession(hass)
    await async_migrate_legacy_token_file(hass, username)
    api = ApiClient(
        username,
        password,
        client,
        token_file_name=get_token_file(hass, username),
        auto_power_on=auto_power_on,
    )

    try:
        await api.start_session()
    except AgreementNotAcceptedError as err:
        _LOGGER.error(
            "Panasonic has updated its account agreements and they need to be "
            "re-accepted. Please re-authenticate the integration to review and accept them."
        )
        raise ConfigEntryAuthFailed("Panasonic account agreements need to be accepted") from err
    except Exception as err:
        if _is_connection_error(err):
            reason = str(err) or type(err).__name__
            raise ConfigEntryNotReady(
                f"Unable to connect to Panasonic Comfort Cloud: {reason}"
            ) from err
        error_msg = str(err).lower()
        if any(kw in error_msg for kw in ["401", "unauthorized", "authentication", "token", "expired"]):
            _LOGGER.error(
                "Authentication has expired or is invalid. Please re-authenticate by removing and re-adding the integration with valid credentials."
            )
        else:
            _LOGGER.error("Authentication failed: %s", err)
        raise ConfigEntryAuthFailed(f"Authentication failed: {err}") from err

    # Dismiss any stale auth expired notification on successful setup
    async_dismiss(hass, NOTIFICATION_AUTH_EXPIRED)

    if not api.has_devices:
        _LOGGER.error("Could not find any Panasonic Comfort Cloud Devices")
        return False

    # Set up Panasonic slice
    from .panasonic import async_setup_panasonic
    data_coordinators, energy_coordinators = await async_setup_panasonic(hass, entry, api)

    # Set up Aquarea slice
    from .aquarea import async_setup_aquarea
    aquarea_coordinators = await async_setup_aquarea(hass, entry, api)

    # Set up HWS slice
    from .hws import async_setup_hws
    hws_coordinators = await async_setup_hws(hass, entry, api)

    integration = await async_get_integration(hass, DOMAIN)
    _LOGGER.info(STARTUP, integration.version)

    # Forward setup to all platforms (thin router files delegate to each slice)
    await hass.config_entries.async_forward_entry_setups(entry, COMPONENT_TYPES)

    # Reload when a multisplitter is added, changed or removed (or the energy
    # sensors are switched with one present), so it takes effect without a
    # restart. Other option changes keep their behaviour.
    multisplitters = _multisplitter_signature(entry)

    async def _async_reload_on_multisplitter_change(
        hass: HomeAssistant, changed: ConfigEntry
    ) -> None:
        if _multisplitter_signature(changed) != multisplitters:
            await hass.config_entries.async_reload(changed.entry_id)

    entry.async_on_unload(
        entry.add_update_listener(_async_reload_on_multisplitter_change)
    )

    return True


async def async_unload_entry(hass: HomeAssistant, entry: ConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, COMPONENT_TYPES)


async def async_remove_entry(hass: HomeAssistant, entry: ConfigEntry) -> None:
    """Remove a config entry."""
    await async_remove_token_file(hass, entry.data[CONF_USERNAME])
