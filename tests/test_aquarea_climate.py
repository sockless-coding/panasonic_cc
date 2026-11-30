"""Tests for the requests the Aquarea climate entity sends."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import AsyncMock, MagicMock

from aio_panasonic_comfort_cloud.constants import AquareaOperationStatus
from homeassistant.components.climate import HVACMode

from custom_components.panasonic_cc.aquarea.climate import (
    AquareaClimateEntity,
    AquareaClimateEntityDescription,
)


def make_entity(zone_id: int = 1) -> AquareaClimateEntity:
    """An entity wired to a mocked api client, skipping coordinator setup."""
    entity = AquareaClimateEntity.__new__(AquareaClimateEntity)
    entity.entity_description = AquareaClimateEntityDescription(
        key=f"zone-{zone_id}", zone_id=zone_id
    )
    entity.coordinator = SimpleNamespace(api_client=AsyncMock(), device=object())
    # Close the delayed-refresh coroutine instead of scheduling it.
    entity.hass = SimpleNamespace(async_create_task=lambda coro: coro.close())
    entity.async_write_ha_state = MagicMock()
    return entity


async def test_turn_off_sends_full_state() -> None:
    """Off resends unit, zones and tank: the cloud ignores a zone-only off (#539)."""
    entity = make_entity(zone_id=2)
    api = entity.coordinator.api_client

    await entity.async_turn_off()

    api.set_aquarea_operation_state.assert_awaited_once_with(
        entity.coordinator.device,
        zone_id=2,
        zone_status=AquareaOperationStatus.Off,
    )
    api.set_aquarea_zone_operation_status.assert_not_called()
    assert entity._attr_hvac_mode == HVACMode.OFF


async def test_set_hvac_mode_off_sends_full_state() -> None:
    entity = make_entity()
    api = entity.coordinator.api_client

    await entity.async_set_hvac_mode(HVACMode.OFF)

    api.set_aquarea_operation_state.assert_awaited_once()
    api.set_aquarea_zone_operation_status.assert_not_called()
