"""Tests for the names of the charging points from the dashboard."""

import aiohttp
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from homeassistant.helpers.aiohttp_client import async_get_clientsession
import pytest

from custom_components.phoenix_charx.charx import (
    CharxConnectionError,
    CharxRequestError,
    get_point_names,
)
from custom_components.phoenix_charx.const import CONFIG_REFRESH_INTERVAL, DOMAIN

from .common import AiohttpClientMocker, Clock, MockConfigEntry
from .conftest import NAMES_URL
from .fake_charx import MAC_ETH0, FakeCharx


def answer(*points: tuple[str, str]) -> dict[str, object]:
    """Return what the controller answers, with a removed charging point too."""
    entries = {
        str(id_): {
            "charging_controller_device_uid": uid,
            "charging_point_name": name,
            "id": id_,
        }
        for id_, (uid, name) in enumerate((("XX99XX", "Removed"), *points), 100)
    }
    return {"charging_points": entries}


def give_names(names_api: AiohttpClientMocker, *points: tuple[str, str]) -> None:
    """Make the controller answer with these names from now on."""
    names_api.clear_requests()
    names_api.get(NAMES_URL, json=answer(*points))


async def setup(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    """Set up the config entry."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()


def device(
    registry: dr.DeviceRegistry, entry: MockConfigEntry, uid: str | None = None
) -> dr.DeviceEntry:
    """Return the device of the controller, or of a charging point."""
    identifier = (DOMAIN, MAC_ETH0 if uid is None else f"{MAC_ETH0}_{uid}")
    return next(
        d
        for d in dr.async_entries_for_config_entry(registry, entry.entry_id)
        if identifier in d.identifiers
    )


async def test_names(
    hass: HomeAssistant,
    charx: FakeCharx,
    entry: MockConfigEntry,
    clock: Clock,
    names_api: AiohttpClientMocker,
    device_registry: dr.DeviceRegistry,
    entity_registry: er.EntityRegistry,
) -> None:
    """Test that the devices get the names of the dashboard."""
    charx.add_point(2, "EF34GH")
    give_names(names_api, ("AB12CD", "ERS_0373_01"), ("EF34GH", "ERS_0373_03"))
    await setup(hass, entry)

    controller = device(device_registry, entry)
    assert controller.name == "ERS_0373_01"
    assert controller.model == "CHARX SEC-3000"
    assert device(device_registry, entry, "EF34GH").name == "ERS_0373_03"
    assert hass.states.get("sensor.ers_0373_01_status") is not None
    assert hass.states.get("sensor.ers_0373_03_status") is not None

    # A name that the user gave stays, also when the dashboard changes.
    device_registry.async_update_device(controller.id, name_by_user="Front door")
    give_names(names_api, ("AB12CD", "Visitors"), ("EF34GH", "Staff"))
    await clock.poll(CONFIG_REFRESH_INTERVAL)
    assert device(device_registry, entry).name == "Visitors"
    assert device(device_registry, entry).name_by_user == "Front door"
    assert device(device_registry, entry, "EF34GH").name == "Staff"
    # Entity IDs do not change with the name of the device.
    assert hass.states.get("sensor.ers_0373_03_status") is not None

    # Names are not read on every update.
    await clock.poll()
    assert names_api.call_count == 1


async def test_new_point_gets_its_name(
    hass: HomeAssistant,
    charx: FakeCharx,
    entry: MockConfigEntry,
    clock: Clock,
    names_api: AiohttpClientMocker,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Test a charging point that is added later, and one without a name."""
    give_names(names_api, ("AB12CD", "ERS_0373_01"), ("EF34GH", "ERS_0373_03"))
    await setup(hass, entry)

    charx.add_point(2, "EF34GH")
    charx.add_point(3, "IJ56KL")
    await clock.poll()
    assert device(device_registry, entry, "EF34GH").name == "ERS_0373_03"
    assert device(device_registry, entry, "IJ56KL").name == "Charging point 3"
    assert device(device_registry, entry).name == "ERS_0373_01"


async def test_refused(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    clock: Clock,
    names_api: AiohttpClientMocker,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Test firmware that wants a login: it is asked only once."""
    await setup(hass, entry)
    assert device(device_registry, entry).name == "CHARX SEC-3000"
    await clock.poll(CONFIG_REFRESH_INTERVAL)
    await clock.poll(CONFIG_REFRESH_INTERVAL)
    assert names_api.call_count == 1


async def test_unreachable(
    hass: HomeAssistant,
    entry: MockConfigEntry,
    clock: Clock,
    names_api: AiohttpClientMocker,
    device_registry: dr.DeviceRegistry,
) -> None:
    """Test that the names are read later when the web server does not answer."""
    names_api.clear_requests()
    names_api.get(NAMES_URL, exc=aiohttp.ClientConnectionError())
    await setup(hass, entry)
    assert device(device_registry, entry).name == "CHARX SEC-3000"

    give_names(names_api, ("AB12CD", "ERS_0372"))
    await clock.poll(CONFIG_REFRESH_INTERVAL)
    assert device(device_registry, entry).name == "ERS_0372"


@pytest.mark.parametrize(
    ("kwargs", "error"),
    [
        ({"status": 403}, CharxRequestError),
        ({"text": "<html>"}, CharxRequestError),
        ({"json": ["not", "a", "dict"]}, CharxRequestError),
        ({"json": {"charging_points": []}}, CharxRequestError),
        ({"exc": TimeoutError()}, CharxConnectionError),
    ],
)
async def test_bad_answers(
    hass: HomeAssistant,
    names_api: AiohttpClientMocker,
    kwargs: dict[str, object],
    error: type[Exception],
) -> None:
    """Test answers that cannot be used."""
    names_api.clear_requests()
    names_api.get(NAMES_URL, **kwargs)  # type: ignore[arg-type]
    with pytest.raises(error):
        await get_point_names(async_get_clientsession(hass), "127.0.0.1")


async def test_odd_entries(hass: HomeAssistant, names_api: AiohttpClientMocker) -> None:
    """Test that entries without a usable UID or name are skipped."""
    names_api.clear_requests()
    names_api.get(
        NAMES_URL,
        json={
            "charging_points": {
                "1": "text",
                "2": {"charging_controller_device_uid": "AB12CD"},
                "3": {"charging_controller_device_uid": "", "charging_point_name": "A"},
                "4": {
                    "charging_controller_device_uid": "CD",
                    "charging_point_name": " ",
                },
                "5": {
                    "charging_controller_device_uid": "EF",
                    "charging_point_name": " B ",
                },
            }
        },
    )
    session = async_get_clientsession(hass)
    assert await get_point_names(session, "127.0.0.1") == {"EF": "B"}
