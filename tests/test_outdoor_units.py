"""Tests for indoor units that share one outdoor unit."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panasonic_cc.const import (
    CONF_OUTDOOR_UNITS,
    DATA_COORDINATORS,
    DOMAIN,
)
from custom_components.panasonic_cc.panasonic import build_outdoor_unit_groups
from custom_components.panasonic_cc.panasonic.coordinator import (
    PanasonicOutdoorUnitEnergyCoordinator,
)


def make_device(device_id: str, name: str) -> SimpleNamespace:
    """Return a stand-in for PanasonicDeviceInfo."""
    return SimpleNamespace(id=device_id, name=name, model="CS-TZ25")


DEVICES = [
    make_device("a", "Bedroom"),
    make_device("b", "Office"),
    make_device("c", "Study"),
    make_device("d", "Living room"),
]


def test_no_groups_configured() -> None:
    """Without configuration every unit stays on its own."""
    assert build_outdoor_unit_groups(None, DEVICES) == []
    assert build_outdoor_unit_groups([], DEVICES) == []


def test_group_members_are_resolved() -> None:
    """A group lists the devices it names, in the configured order."""
    groups = build_outdoor_unit_groups([["b", "a", "c"]], DEVICES)

    assert len(groups) == 1
    group_id, name, members = groups[0]
    assert group_id == "outdoor-a"
    assert name == "Outdoor unit 1"
    assert [member.id for member in members] == ["b", "a", "c"]


def test_unknown_devices_are_ignored() -> None:
    """Devices that are gone from the account are skipped."""
    groups = build_outdoor_unit_groups([["a", "gone", "b"]], DEVICES)

    assert [member.id for member in groups[0][2]] == ["a", "b"]


def test_group_needs_two_members() -> None:
    """A single unit is not a shared outdoor unit."""
    assert build_outdoor_unit_groups([["a"], ["b", "gone"]], DEVICES) == []


def test_device_joins_only_the_first_group() -> None:
    """A device listed twice stays in the first group."""
    groups = build_outdoor_unit_groups([["a", "b"], ["b", "c"], ["c", "d"]], DEVICES)

    assert [[member.id for member in members] for _, _, members in groups] == [
        ["a", "b"],
        ["c", "d"],
    ]
    assert [name for _, name, _ in groups] == ["Outdoor unit 1", "Outdoor unit 2"]


def test_outdoor_unit_coordinator_is_its_own_device(hass: HomeAssistant) -> None:
    """The group reports as one device, not as its first member."""
    api = MagicMock()
    api.app_version = "1.0.0"
    coordinator = PanasonicOutdoorUnitEnergyCoordinator(
        hass, {}, api, DEVICES[0], "outdoor-a", "Outdoor unit 1"
    )

    assert coordinator.device_id == "outdoor-a"
    assert coordinator.device_info["identifiers"] == {(DOMAIN, "outdoor-a")}
    assert coordinator.device_info["name"] == "Outdoor unit 1"
    assert "Outdoor unit 1" in coordinator.name


async def test_options_flow_groups_units(hass: HomeAssistant) -> None:
    """The options flow offers the devices and stores the groups."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={}, options={}, version=3, minor_version=1
    )
    entry.add_to_hass(hass)
    hass.data[DOMAIN] = {
        DATA_COORDINATORS: [
            SimpleNamespace(device_id=device.id, _device_info=device)
            for device in DEVICES
        ]
    }

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})
    assert result["step_id"] == "outdoor_units"
    # Energy sensors are off by default, so the page warns about it.
    assert "turned off" in result["description_placeholders"]["energy_notice"]

    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {"outdoor_unit": ["a", "b"], "add_another_group": True},
    )
    # A second group page opens and no longer offers the grouped units.
    assert result["step_id"] == "outdoor_units"
    offered = [o["value"] for o in result["data_schema"].schema["outdoor_unit"].config["options"]]
    assert "a" not in offered and "b" not in offered

    result = await hass.config_entries.options.async_configure(
        result["flow_id"], {"outdoor_unit": ["c", "d"]}
    )

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"][CONF_OUTDOOR_UNITS] == [["a", "b"], ["c", "d"]]


async def test_options_flow_skips_grouping_with_one_device(
    hass: HomeAssistant,
) -> None:
    """With a single unit there is nothing to group."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={}, options={}, version=3, minor_version=1
    )
    entry.add_to_hass(hass)
    hass.data[DOMAIN] = {
        DATA_COORDINATORS: [
            SimpleNamespace(device_id="a", _device_info=DEVICES[0])
        ]
    }

    result = await hass.config_entries.options.async_init(entry.entry_id)
    result = await hass.config_entries.options.async_configure(result["flow_id"], {})

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert CONF_OUTDOOR_UNITS not in result["data"]


async def test_setup_creates_one_energy_coordinator_per_outdoor_unit(
    hass: HomeAssistant,
) -> None:
    """Grouped units share one energy coordinator, the others keep theirs."""
    from unittest.mock import AsyncMock, patch

    from homeassistant.helpers import device_registry as dr

    from custom_components.panasonic_cc.const import (
        CONF_ENABLE_DAILY_ENERGY_SENSOR,
        ENERGY_COORDINATORS,
    )
    from custom_components.panasonic_cc.panasonic import async_setup_panasonic

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={},
        options={
            CONF_ENABLE_DAILY_ENERGY_SENSOR: True,
            CONF_OUTDOOR_UNITS: [["a", "b", "c"]],
        },
        version=3,
        minor_version=1,
    )
    entry.add_to_hass(hass)
    api = MagicMock()
    api.app_version = "1.0.0"
    api.get_devices.return_value = DEVICES

    def fake_device_coordinator(_hass, _config, _api, device):
        coordinator = MagicMock()
        coordinator.device_id = device.id
        coordinator._device_info = device
        coordinator.api_client = api
        coordinator.async_config_entry_first_refresh = AsyncMock()
        return coordinator

    def fake_energy_coordinator(_hass, _config, _api, device):
        coordinator = MagicMock()
        coordinator.device_id = device.id
        coordinator.async_config_entry_first_refresh = AsyncMock()
        return coordinator

    with (
        patch(
            "custom_components.panasonic_cc.panasonic.PanasonicDeviceCoordinator",
            side_effect=fake_device_coordinator,
        ),
        patch(
            "custom_components.panasonic_cc.panasonic.PanasonicDeviceEnergyCoordinator",
            side_effect=fake_energy_coordinator,
        ),
        patch(
            "custom_components.panasonic_cc.panasonic.PanasonicOutdoorUnitEnergyCoordinator",
            side_effect=lambda _h, _c, _a, device, group_id, name: SimpleNamespace(
                device_id=group_id,
                source=device.id,
                async_config_entry_first_refresh=AsyncMock(),
            ),
        ),
        patch(
            "custom_components.panasonic_cc.panasonic.PanasonicWeeklyTimerCoordinator",
            side_effect=lambda *_a: SimpleNamespace(
                async_config_entry_first_refresh=AsyncMock(side_effect=ValueError)
            ),
        ),
    ):
        hass.data.setdefault(DOMAIN, {})
        _, energy = await async_setup_panasonic(hass, entry, api)

    assert [coordinator.device_id for coordinator in energy] == ["d", "outdoor-a"]
    assert energy[1].source == "a"
    assert hass.data[DOMAIN][ENERGY_COORDINATORS] == energy

    registry = dr.async_get(hass)
    outdoor = registry.async_get_device_by_identifier((DOMAIN, "outdoor-a"), entry.entry_id)
    assert outdoor is not None
    for member in ("a", "b", "c"):
        device = registry.async_get_device_by_identifier((DOMAIN, member), entry.entry_id)
        assert device.via_device_id == outdoor.id
    living_room = registry.async_get_device_by_identifier((DOMAIN, "d"), entry.entry_id)
    assert living_room.via_device_id is None
