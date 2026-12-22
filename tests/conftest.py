"""Fixtures for the Phoenix Contact CHARX tests."""

from collections.abc import AsyncIterator, Iterator
from unittest.mock import patch

from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
import pytest

from custom_components.phoenix_charx.const import CONF_UNIT_ID, DOMAIN

from .common import AiohttpClientMocker, Clock, MockConfigEntry
from .fake_charx import MAC_ETH0, FakeCharx

NAMES_URL = "http://127.0.0.1/api/v1.0/charging-points"


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Load the integration from this repository."""


@pytest.fixture(autouse=True)
def _short_timeout() -> Iterator[None]:
    """Do not wait long for a controller that never answers."""
    original = __import__(
        "custom_components.phoenix_charx.charx.client", fromlist=["x"]
    ).AsyncModbusTcpClient

    def create(*args: object, **kwargs: object) -> object:
        return original(*args, **{**kwargs, "timeout": 0.3})

    with patch(
        "custom_components.phoenix_charx.charx.client.AsyncModbusTcpClient", create
    ):
        yield


@pytest.fixture(autouse=True)
def names_api(aioclient_mock: AiohttpClientMocker) -> AiohttpClientMocker:
    """Answer like firmware that wants a login, unless a test gives names."""
    aioclient_mock.get(NAMES_URL, status=404)
    return aioclient_mock


@pytest.fixture
def all_entities_enabled() -> Iterator[None]:
    """Also create the entities that are disabled by default."""
    with patch(
        "homeassistant.helpers.entity.Entity.entity_registry_enabled_default", True
    ):
        yield


@pytest.fixture
async def charx(socket_enabled: None) -> AsyncIterator[FakeCharx]:
    """Return a running fake controller."""
    async with FakeCharx() as fake:
        yield fake


@pytest.fixture
def entry_options() -> dict[str, object]:
    """Return the options of the config entry."""
    return {}


@pytest.fixture
def entry(
    hass: HomeAssistant, charx: FakeCharx, entry_options: dict[str, object]
) -> MockConfigEntry:
    """Return a config entry for the fake controller."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        title="CHARX SEC-3000",
        unique_id=MAC_ETH0,
        data={CONF_HOST: "127.0.0.1", CONF_PORT: charx.port, CONF_UNIT_ID: 1},
        options=entry_options,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def clock(
    hass: HomeAssistant, entry: MockConfigEntry, charx: FakeCharx
) -> Iterator[Clock]:
    """Control the time that the coordinator sees."""
    clock = Clock(hass, entry)
    charx.clock = clock
    with patch("custom_components.phoenix_charx.coordinator.monotonic", clock):
        yield clock


@pytest.fixture
async def loaded(
    hass: HomeAssistant, entry: MockConfigEntry, clock: Clock
) -> MockConfigEntry:
    """Return a config entry that is set up."""
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()
    return entry
