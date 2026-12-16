"""Tests for indoor units that share one outdoor unit."""

from __future__ import annotations

from types import SimpleNamespace
from unittest.mock import MagicMock

from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.panasonic_cc.const import (
    CONF_MULTISPLITTER_UNITS,
    DATA_COORDINATORS,
    DOMAIN,
    SUBENTRY_MULTISPLITTER,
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
    groups = build_outdoor_unit_groups([("s1", "Upstairs", ["b", "a", "c"])], DEVICES)

    assert len(groups) == 1
    group_id, name, members = groups[0]
    assert group_id == "s1"
    assert name == "Upstairs Multisplitter"
    assert [member.id for member in members] == ["b", "a", "c"]


def test_unknown_devices_are_ignored() -> None:
    """Devices that are gone from the account are skipped."""
    groups = build_outdoor_unit_groups([("s1", "G", ["a", "gone", "b"])], DEVICES)

    assert [member.id for member in groups[0][2]] == ["a", "b"]


def test_group_needs_two_members() -> None:
    """A single unit is not a shared outdoor unit."""
    assert build_outdoor_unit_groups([("s1", "G", ["a"]), ("s2", "H", ["b", "gone"])], DEVICES) == []


def test_device_joins_only_the_first_group() -> None:
    """A device listed twice stays in the first group."""
    groups = build_outdoor_unit_groups([("s1", "One", ["a", "b"]), ("s2", "Two", ["b", "c"]), ("s3", "Three", ["c", "d"])], DEVICES)

    assert [[member.id for member in members] for _, _, members in groups] == [
        ["a", "b"],
        ["c", "d"],
    ]
    assert [name for _, name, _ in groups] == ["One Multisplitter", "Three Multisplitter"]


def test_outdoor_unit_coordinator_is_its_own_device(hass: HomeAssistant) -> None:
    """The group reports as one device, not as its first member."""
    api = MagicMock()
    api.app_version = "1.0.0"
    coordinator = PanasonicOutdoorUnitEnergyCoordinator(
        hass, {}, api, DEVICES[0], "one", "Outdoor unit 1"
    )

    assert coordinator.device_id == "one"
    assert coordinator.device_info["identifiers"] == {(DOMAIN, "one")}
    assert coordinator.device_info["name"] == "Outdoor unit 1"
    assert "Outdoor unit 1" in coordinator.name


def _entry_with_devices(hass: HomeAssistant, **kwargs) -> MockConfigEntry:
    """Return a loaded-looking entry whose coordinators know DEVICES."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={}, version=3, minor_version=1, **kwargs
    )
    entry.add_to_hass(hass)
    hass.data[DOMAIN] = {
        DATA_COORDINATORS: [
            SimpleNamespace(device_id=device.id, _device_info=device)
            for device in DEVICES
        ]
    }
    return entry


async def test_subentry_flow_adds_multisplitters(hass: HomeAssistant) -> None:
    """Each multisplitter is a subentry, and its units are not offered again."""
    entry = _entry_with_devices(hass)

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_MULTISPLITTER), context={"source": "user"}
    )
    assert result["step_id"] == "user"
    # The energy option is on the form, ticked, so it can be enabled in this step.
    energy_key = next(
        key for key in result["data_schema"].schema if key == "enable_daily_energy_sensor"
    )
    assert energy_key.default() is True
    name_key = next(key for key in result["data_schema"].schema if key == "name")
    assert name_key.description == {"suggested_value": ""}
    assert entry.options.get("enable_daily_energy_sensor") is None

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"name": "Upstairs", "units": ["a", "b"], "enable_daily_energy_sensor": True},
    )
    assert entry.options["enable_daily_energy_sensor"] is True
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "Upstairs"
    assert result["data"] == {CONF_MULTISPLITTER_UNITS: ["a", "b"]}

    second = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_MULTISPLITTER), context={"source": "user"}
    )
    offered = [
        option["value"]
        for option in second["data_schema"].schema["units"].config["options"]
    ]
    assert offered == ["c", "d"]

    result = await hass.config_entries.subentries.async_configure(
        second["flow_id"], {"units": ["c", "d"]}
    )
    assert result["title"] == "Multisplitter 2"


async def test_subentry_flow_needs_two_units(hass: HomeAssistant) -> None:
    """A single indoor unit is not a multisplitter."""
    entry = _entry_with_devices(hass)

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_MULTISPLITTER), context={"source": "user"}
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"units": ["a"]}
    )

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"units": "select_two_units"}


async def test_subentry_flow_reconfigure(hass: HomeAssistant) -> None:
    """A multisplitter can be changed and may keep its own units."""
    from homeassistant.config_entries import ConfigSubentryData

    entry = _entry_with_devices(
        hass,
        subentries_data=[
            ConfigSubentryData(
                data={CONF_MULTISPLITTER_UNITS: ["a", "b"]},
                subentry_id="one",
                subentry_type=SUBENTRY_MULTISPLITTER,
                title="Upstairs",
                unique_id=None,
            )
        ],
    )

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_MULTISPLITTER),
        context={"source": "reconfigure", "subentry_id": "one"},
    )
    offered = [
        option["value"]
        for option in result["data_schema"].schema["units"].config["options"]
    ]
    assert "a" in offered and "b" in offered

    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"], {"name": "Downstairs", "units": ["a", "b", "c"]}
    )
    assert result["type"] is FlowResultType.ABORT
    subentry = entry.subentries["one"]
    assert subentry.title == "Downstairs"
    assert subentry.data[CONF_MULTISPLITTER_UNITS] == ["a", "b", "c"]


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

    from homeassistant.config_entries import ConfigSubentryData

    entry = MockConfigEntry(
        domain=DOMAIN,
        data={},
        options={CONF_ENABLE_DAILY_ENERGY_SENSOR: True},
        subentries_data=[
            ConfigSubentryData(
                data={CONF_MULTISPLITTER_UNITS: ["a", "b", "c"]},
                subentry_id="one",
                subentry_type=SUBENTRY_MULTISPLITTER,
                title="Upstairs",
                unique_id=None,
            )
        ],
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

    assert [coordinator.device_id for coordinator in energy] == ["d", "one"]
    assert energy[1].source == "a"
    assert hass.data[DOMAIN][ENERGY_COORDINATORS] == energy

    registry = dr.async_get(hass)
    outdoor = registry.async_get_device_by_identifier((DOMAIN, "one"), entry.entry_id)
    assert outdoor is not None
    for member in ("a", "b", "c"):
        device = registry.async_get_device_by_identifier((DOMAIN, member), entry.entry_id)
        assert device.via_device_id == outdoor.id
    living_room = registry.async_get_device_by_identifier((DOMAIN, "d"), entry.entry_id)
    assert living_room.via_device_id is None

    # The members and the outdoor unit are listed under the multisplitter
    assert outdoor.config_subentry_id == "one"
    for member in ("a", "b", "c"):
        device = registry.async_get_device_by_identifier((DOMAIN, member), entry.entry_id)
        assert device.config_subentry_id == "one"
    assert living_room.config_subentry_id is None


def test_entities_are_added_under_their_multisplitter(hass: HomeAssistant) -> None:
    """Entities of grouped units are added with the subentry, others without."""
    from custom_components.panasonic_cc.const import MULTISPLITTER_SUBENTRIES
    from custom_components.panasonic_cc.subentries import with_multisplitters

    hass.data[DOMAIN] = {MULTISPLITTER_SUBENTRIES: {"a": "one", "one": "one"}}
    calls = []

    def fake_add(entities, update_before_add=False, **kwargs):
        calls.append(([e.id for e in entities], kwargs))

    def entity(device_id):
        return SimpleNamespace(
            id=device_id, device_info={"identifiers": {(DOMAIN, device_id)}}
        )

    with_multisplitters(hass, fake_add)([entity("a"), entity("d"), entity("one")])

    assert (["a", "one"], {"config_subentry_id": "one"}) in calls
    assert (["d"], {}) in calls


def test_device_name_is_not_repeated() -> None:
    """A name that already says multisplitter is kept as it is."""
    groups = build_outdoor_unit_groups([("s1", "Multisplitter 2", ["a", "b"])], DEVICES)

    assert groups[0][1] == "Multisplitter 2"


async def test_removing_a_multisplitter_keeps_the_indoor_units(
    hass: HomeAssistant,
) -> None:
    """Home Assistant deletes what a subentry owns, so the units are moved out first."""
    from homeassistant.config_entries import ConfigSubentryData
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    entry = _entry_with_devices(
        hass,
        subentries_data=[
            ConfigSubentryData(
                data={CONF_MULTISPLITTER_UNITS: ["a", "b"]},
                subentry_id="one",
                subentry_type=SUBENTRY_MULTISPLITTER,
                title="Upstairs",
                unique_id=None,
            )
        ],
    )
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    members = {}
    for device_id in ("a", "b", "one"):
        device = devices.async_get_or_create(
            config_entry_id=entry.entry_id,
            config_subentry_id="one",
            identifiers={(DOMAIN, device_id)},
            name=device_id,
        )
        members[device_id] = entities.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{device_id}-temp",
            config_entry=entry,
            config_subentry_id="one",
            device_id=device.id,
        ).entity_id

    result = await hass.config_entries.subentries.async_init(
        (entry.entry_id, SUBENTRY_MULTISPLITTER),
        context={"source": "reconfigure", "subentry_id": "one"},
    )
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"units": ["a", "b"], "remove_multisplitter": True},
    )
    await hass.async_block_till_done()

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "multisplitter_removed"
    assert "one" not in entry.subentries
    for device_id in ("a", "b"):
        device = devices.async_get_device_by_identifier(
            (DOMAIN, device_id), entry.entry_id
        )
        assert device is not None and device.config_subentry_id is None
        assert entities.async_get(members[device_id]) is not None
    # The outdoor unit device goes with the multisplitter
    assert devices.async_get_device_by_identifier((DOMAIN, "one"), entry.entry_id) is None


async def test_moving_a_device_into_a_multisplitter_keeps_its_entities(
    hass: HomeAssistant,
) -> None:
    """Existing units join a multisplitter without losing their entities."""
    from homeassistant.config_entries import ConfigSubentryData
    from homeassistant.helpers import device_registry as dr, entity_registry as er

    from custom_components.panasonic_cc.subentries import register_device

    entry = _entry_with_devices(
        hass,
        subentries_data=[
            ConfigSubentryData(
                data={CONF_MULTISPLITTER_UNITS: ["a", "b"]},
                subentry_id="one",
                subentry_type=SUBENTRY_MULTISPLITTER,
                title="Upstairs",
                unique_id=None,
            )
        ],
    )
    devices = dr.async_get(hass)
    entities = er.async_get(hass)
    device = devices.async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={(DOMAIN, "a")}, name="a"
    )
    entity = entities.async_get_or_create(
        "sensor", DOMAIN, "a-temp", config_entry=entry, device_id=device.id
    )
    entities.async_update_entity(entity.entity_id, name="My own name")

    register_device(
        devices, entry.entry_id, "one", identifiers={(DOMAIN, "a")}, name="a"
    )

    device = devices.async_get_device_by_identifier((DOMAIN, "a"), entry.entry_id)
    assert device.config_subentry_id == "one"
    kept = entities.async_get(entity.entity_id)
    assert kept is not None
    assert kept.config_subentry_id == "one"
    assert kept.name == "My own name"
