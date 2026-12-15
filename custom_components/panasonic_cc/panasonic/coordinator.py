"""Coordinators for Panasonic Comfort Cloud devices."""
import asyncio
import logging
from datetime import timedelta

from aiohttp import ClientResponseError
from homeassistant.components.persistent_notification import async_create, async_dismiss
from homeassistant.core import HomeAssistant
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.helpers.entity import DeviceInfo
from homeassistant.helpers.storage import Store

from aio_panasonic_comfort_cloud import (
    ApiClient,
    PanasonicDevice,
    PanasonicDeviceInfo,
    PanasonicDeviceEnergy,
    ChangeRequestBuilder,
    WeeklyTimer,
    WeeklyTimerPattern,
)
from aio_panasonic_comfort_cloud.constants import WeeklyTimerWeekday

from ..const import (
    DOMAIN,
    MANUFACTURER,
    NOTIFICATION_AUTH_EXPIRED,
    DEFAULT_DEVICE_FETCH_INTERVAL,
    DEFAULT_ENERGY_FETCH_INTERVAL,
    CONF_DEVICE_FETCH_INTERVAL,
    CONF_ENERGY_FETCH_INTERVAL,
)
from ..error_handler import classify_error, FriendlyError, ErrorCategory

MAX_CONSECUTIVE_FAILURES = 5
BACKOFF_MULTIPLIER = 2
MAX_UPDATE_INTERVAL = 600  # seconds

_LOGGER = logging.getLogger(__name__)


def _is_auth_error(err: Exception) -> bool:
    """Check if an exception is caused by authentication failure."""
    if isinstance(err, ClientResponseError) and err.status == 401:
        return True
    error_str = str(err).lower()
    return any(kw in error_str for kw in ["401", "unauthorized", "authentication", "token", "expired", "invalid session"])


def _create_auth_expired_notification(hass: HomeAssistant) -> None:
    """Create a persistent notification for expired authentication."""
    async_create(
        hass,
        message="Panasonic Comfort Cloud authentication has expired. Please re-authenticate by removing and re-adding the integration.",
        title="Panasonic Comfort Cloud - Authentication Expired",
        notification_id=NOTIFICATION_AUTH_EXPIRED,
    )


class PanasonicDeviceCoordinator(DataUpdateCoordinator[int]):
    """Panasonic device data coordinator."""

    def __init__(
        self,
        hass: HomeAssistant,
        config: dict,
        api_client: ApiClient,
        device_info: PanasonicDeviceInfo,
    ) -> None:
        """Initialize the coordinator."""
        self._base_interval = config.get(
            CONF_DEVICE_FETCH_INTERVAL, DEFAULT_DEVICE_FETCH_INTERVAL
        )
        super().__init__(
            hass,
            _LOGGER,
            name=f"Panasonic Device Coordinator ({device_info.name})",
            update_interval=timedelta(seconds=self._base_interval),
        )
        self._api_client = api_client
        self._device_info = device_info
        self._device: PanasonicDevice | None = None
        self._update_id = 0
        self._store = Store(hass, version=1, key=f"panasonic_cc_{device_info.id}")
        self._refresh_task: asyncio.Task | None = None
        self._consecutive_failures = 0
        self._auth_failed = False
        self._last_error: FriendlyError | None = None
        self._last_command_error: FriendlyError | None = None

    @property
    def last_error(self) -> FriendlyError | None:
        """Return the last error that occurred."""
        return self._last_error

    @property
    def last_command_error(self) -> FriendlyError | None:
        """Return the last command error that occurred."""
        return self._last_command_error

    @property
    def connection_status(self) -> str:
        """Return the current connection status."""
        if self._auth_failed:
            return "authentication_error"
        if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            return "disconnected"
        if self._consecutive_failures > 0:
            return "degraded"
        return "connected"

    @property
    def device(self) -> PanasonicDevice:
        """Return the current device state."""
        if self._device is None:
            raise ValueError("Device has not been initialized")
        return self._device

    @property
    def api_client(self) -> ApiClient:
        """Return the API client."""
        return self._api_client

    @property
    def device_id(self) -> str:
        """Return the device ID."""
        return self._device_info.id

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_info.id)},
            manufacturer=MANUFACTURER,
            model=self._device_info.model,
            name=self._device_info.name,
            sw_version=self._api_client.app_version,
        )

    def get_change_request_builder(self) -> ChangeRequestBuilder:
        """Get a change request builder for the current device."""
        return self._api_client.new_change_request(self.device)

    async def async_apply_changes(self, request_builder: ChangeRequestBuilder) -> None:
        """Apply changes to the device."""
        try:
            await self._api_client.set_device_raw(self.device, request_builder.build())
            # Clear command error on success
            self._last_command_error = None
        except Exception as err:
            friendly = classify_error(err)
            self._last_command_error = friendly
            # Also track the failure in the consecutive failures counter
            # so the connection status sensor reflects the device state
            self._handle_failure(err)
            _LOGGER.warning(
                "%s Command failed: %s — %s",
                self._device_info.name,
                friendly.title,
                friendly.message,
            )
            # Notify listeners so the connection status sensor updates immediately
            self.async_update_listeners()
            raise

    async def async_schedule_refresh(self) -> None:
        """Schedule a debounced refresh of device data."""
        if self._refresh_task is not None:
            self._refresh_task.cancel()
            self._refresh_task = None

        async def _delayed_refresh() -> None:
            try:
                await asyncio.sleep(2)
                await self.async_request_refresh()
            except asyncio.CancelledError:
                pass
            finally:
                # A cancelled task finishes after its replacement was
                # stored; only clear the reference if it's still ours.
                if self._refresh_task is asyncio.current_task():
                    self._refresh_task = None

        self._refresh_task = self.hass.async_create_task(_delayed_refresh())

    async def async_get_stored_data(self) -> dict:
        """Get stored data."""
        data = await self._store.async_load()
        return data if data is not None else {}

    async def async_store_data(self, data: dict) -> None:
        """Store data."""
        await self._store.async_save(data)

    async def _async_update_data(self) -> int:
        """Fetch data from API."""
        if self._auth_failed:
            raise UpdateFailed("Authentication failed — coordinator disabled")

        try:
            if self._device is None:
                self._device = await self._api_client.get_device(self._device_info)
                _LOGGER.debug(
                    "%s Device features - Nanoe: %s, Eco Navi: %s, AI Eco: %s",
                    self._device_info.name,
                    self._device.has_nanoe,
                    self._device.has_eco_navi,
                    self._device.has_eco_function,
                )
                self._update_id = 1
                self._reset_backoff()
                return self._update_id
            if await self._api_client.try_update_device(self._device):
                self._update_id += 1
            # Any successful poll means the API is reachable again,
            # even when nothing on the device changed.
            self._reset_backoff()
        except Exception as err:
            if _is_auth_error(err):
                self._auth_failed = True
                _LOGGER.error(
                    "%s Authentication has expired or is invalid. Please re-authenticate by removing and re-adding the integration.",
                    self._device_info.name,
                    exc_info=True,
                )
                _create_auth_expired_notification(self.hass)
                raise UpdateFailed("Authentication failed — coordinator disabled") from err
            self._handle_failure(err)
            friendly = classify_error(err)
            raise UpdateFailed(f"{friendly.title}: {friendly.message}") from err
        return self._update_id

    def _reset_backoff(self) -> None:
        """Reset circuit breaker and restore base polling interval."""
        if self._consecutive_failures > 0:
            _LOGGER.debug(
                "%s API recovered after %d consecutive failure(s)",
                self._device_info.name,
                self._consecutive_failures,
            )
        self._consecutive_failures = 0
        self._last_error = None
        self.update_interval = timedelta(seconds=self._base_interval)

    def _handle_failure(self, err: Exception | None = None) -> None:
        """Handle API failure with exponential backoff."""
        self._consecutive_failures += 1
        new_interval = min(
            self._base_interval * (BACKOFF_MULTIPLIER ** self._consecutive_failures),
            MAX_UPDATE_INTERVAL,
        )
        self.update_interval = timedelta(seconds=new_interval)
        if err is not None:
            self._last_error = classify_error(err)
            _LOGGER.warning(
                "%s API failure %d/%d — %s: %s — polling interval increased to %ds",
                self._device_info.name,
                self._consecutive_failures,
                MAX_CONSECUTIVE_FAILURES,
                self._last_error.title,
                self._last_error.message,
                new_interval,
            )
        else:
            _LOGGER.warning(
                "%s API failure %d/%d — polling interval increased to %ds",
                self._device_info.name,
                self._consecutive_failures,
                MAX_CONSECUTIVE_FAILURES,
                new_interval,
            )


class PanasonicDeviceEnergyCoordinator(DataUpdateCoordinator[int]):
    """Panasonic device energy data coordinator."""

    def __init__(
        self,
        hass: HomeAssistant,
        config: dict,
        api_client: ApiClient,
        device_info: PanasonicDeviceInfo,
    ) -> None:
        """Initialize the coordinator."""
        self._base_interval = config.get(
            CONF_ENERGY_FETCH_INTERVAL, DEFAULT_ENERGY_FETCH_INTERVAL
        )
        super().__init__(
            hass,
            _LOGGER,
            name=f"Panasonic Energy Coordinator ({device_info.name})",
            update_interval=timedelta(seconds=self._base_interval),
        )
        self._api_client = api_client
        self._device_info = device_info
        self._energy: PanasonicDeviceEnergy | None = None
        self._update_id = 0
        self._consecutive_failures = 0
        self._auth_failed = False
        self._last_error: FriendlyError | None = None

    @property
    def last_error(self) -> FriendlyError | None:
        """Return the last error that occurred."""
        return self._last_error

    @property
    def connection_status(self) -> str:
        """Return the current connection status."""
        if self._auth_failed:
            return "authentication_error"
        if self._consecutive_failures >= MAX_CONSECUTIVE_FAILURES:
            return "disconnected"
        if self._consecutive_failures > 0:
            return "degraded"
        return "connected"

    @property
    def api_client(self) -> ApiClient:
        """Return the API client."""
        return self._api_client

    @property
    def device_id(self) -> str:
        """Return the device ID."""
        return self._device_info.id

    @property
    def energy(self) -> PanasonicDeviceEnergy | None:
        """Return the current energy data."""
        return self._energy

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_info.id)},
            manufacturer=MANUFACTURER,
            model=self._device_info.model,
            name=self._device_info.name,
            sw_version=self._api_client.app_version,
        )

    async def _async_update_data(self) -> int:
        """Fetch energy data from API."""
        if self._auth_failed:
            raise UpdateFailed("Authentication failed — coordinator disabled")

        try:
            if self._energy is None:
                self._energy = await self._api_client.async_get_energy(self._device_info)
                self._update_id = 1
                self._reset_backoff()
                return self._update_id
            if await self._api_client.async_try_update_energy(self._energy):
                self._update_id += 1
            # Any successful poll means the API is reachable again,
            # even when nothing on the device changed.
            self._reset_backoff()
        except Exception as err:
            if _is_auth_error(err):
                self._auth_failed = True
                _LOGGER.error(
                    "%s Authentication has expired or is invalid. Please re-authenticate by removing and re-adding the integration.",
                    self._device_info.name,
                    exc_info=True,
                )
                _create_auth_expired_notification(self.hass)
                raise UpdateFailed("Authentication failed — coordinator disabled") from err
            self._handle_failure(err)
            friendly = classify_error(err)
            raise UpdateFailed(f"{friendly.title}: {friendly.message}") from err
        return self._update_id

    def _reset_backoff(self) -> None:
        """Reset circuit breaker and restore base polling interval."""
        if self._consecutive_failures > 0:
            _LOGGER.debug(
                "%s Energy API recovered after %d consecutive failure(s)",
                self._device_info.name,
                self._consecutive_failures,
            )
        self._consecutive_failures = 0
        self._last_error = None
        self.update_interval = timedelta(seconds=self._base_interval)

    def _handle_failure(self, err: Exception | None = None) -> None:
        """Handle API failure with exponential backoff."""
        self._consecutive_failures += 1
        new_interval = min(
            self._base_interval * (BACKOFF_MULTIPLIER ** self._consecutive_failures),
            MAX_UPDATE_INTERVAL,
        )
        self.update_interval = timedelta(seconds=new_interval)
        if err is not None:
            self._last_error = classify_error(err)
            _LOGGER.warning(
                "%s Energy API failure %d/%d — %s: %s — polling interval increased to %ds",
                self._device_info.name,
                self._consecutive_failures,
                MAX_CONSECUTIVE_FAILURES,
                self._last_error.title,
                self._last_error.message,
                new_interval,
            )
        else:
            _LOGGER.warning(
                "%s Energy API failure %d/%d — polling interval increased to %ds",
                self._device_info.name,
                self._consecutive_failures,
                MAX_CONSECUTIVE_FAILURES,
                new_interval,
            )


class PanasonicOutdoorUnitEnergyCoordinator(PanasonicDeviceEnergyCoordinator):
    """Energy coordinator for an outdoor unit shared by several indoor units.

    On a multi-split system the cloud reports the consumption of the whole
    outdoor unit for every indoor unit. Polling one member gives the total, so
    the group is exposed once, as its own device, instead of once per member.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        config: dict,
        api_client: ApiClient,
        device_info: PanasonicDeviceInfo,
        group_id: str,
        group_name: str,
    ) -> None:
        """Initialize the coordinator with the first member as data source."""
        super().__init__(hass, config, api_client, device_info)
        self._group_id = group_id
        self._group_name = group_name
        self.name = f"Panasonic Energy Coordinator ({group_name})"

    @property
    def device_id(self) -> str:
        """Return the id of the outdoor unit device."""
        return self._group_id

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information for the outdoor unit."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._group_id)},
            manufacturer=MANUFACTURER,
            model=self._device_info.model,
            name=self._group_name,
            sw_version=self._api_client.app_version,
        )


class PanasonicWeeklyTimerCoordinator(DataUpdateCoordinator[int]):
    """Weekly timer (weekly schedule) coordinator for an air conditioner.

    Polled at the energy interval: the schedule only changes when someone
    edits it, so it doesn't need the device status cadence.
    """

    def __init__(
        self,
        hass: HomeAssistant,
        config: dict,
        api_client: ApiClient,
        device_info: PanasonicDeviceInfo,
    ) -> None:
        """Initialize the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name=f"Panasonic Weekly Timer Coordinator ({device_info.name})",
            update_interval=timedelta(
                seconds=config.get(CONF_ENERGY_FETCH_INTERVAL, DEFAULT_ENERGY_FETCH_INTERVAL)
            ),
        )
        self._api_client = api_client
        self._device_info = device_info
        self._weekly_timer: WeeklyTimer | None = None
        self._update_id = 0

    @property
    def device_id(self) -> str:
        """Return the device ID, matching PanasonicDeviceCoordinator.device_id."""
        return self._device_info.id

    @property
    def device_info(self) -> DeviceInfo:
        """Return device information."""
        return DeviceInfo(
            identifiers={(DOMAIN, self._device_info.id)},
            manufacturer=MANUFACTURER,
            model=self._device_info.model,
            name=self._device_info.name,
            sw_version=self._api_client.app_version,
        )

    @property
    def weekly_timer(self) -> WeeklyTimer:
        """Return the current weekly schedule."""
        if self._weekly_timer is None:
            raise ValueError("Weekly timer has not been initialized")
        return self._weekly_timer

    async def _async_update_data(self) -> int:
        """Fetch the weekly schedule from the API."""
        try:
            if self._weekly_timer is None:
                self._weekly_timer = await self._api_client.get_weekly_timer(self._device_info)
                self._update_id += 1
            elif await self._api_client.try_update_weekly_timer(self._device_info, self._weekly_timer):
                self._update_id += 1
        except Exception as err:
            friendly = classify_error(err)
            raise UpdateFailed(f"{friendly.title}: {friendly.message}") from err
        return self._update_id

    async def async_set_enabled(self, enabled: bool) -> None:
        """Turn the schedule on or off, keeping its patterns."""
        self._weekly_timer = await self._api_client.set_weekly_timer_enabled(self._device_info, enabled)
        self._update_id += 1
        self.async_set_updated_data(self._update_id)

    async def async_set_days(
        self,
        weekdays: list[WeeklyTimerWeekday],
        patterns: list[WeeklyTimerPattern],
        enabled: bool,
    ) -> None:
        """Replace the patterns of the given days and save the schedule.

        Re-reads the schedule first so changes made elsewhere (e.g. the app)
        to the other days aren't overwritten with a stale copy.
        """
        weekly_timer = await self._api_client.get_weekly_timer(self._device_info)
        for weekday in weekdays:
            # Each day gets its own pattern objects; they're mutable.
            weekly_timer.day(weekday).set_patterns(
                [WeeklyTimerPattern(pattern.raw) for pattern in patterns]
            )
        weekly_timer.enabled = enabled
        await self._api_client.set_weekly_timer(weekly_timer)
        self._weekly_timer = weekly_timer
        self._update_id += 1
        self.async_set_updated_data(self._update_id)
