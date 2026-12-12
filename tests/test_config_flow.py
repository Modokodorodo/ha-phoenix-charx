"""Tests for the config flow."""

from collections.abc import Iterator
from unittest.mock import AsyncMock, patch

from homeassistant.config_entries import SOURCE_DHCP, SOURCE_USER
from homeassistant.const import CONF_HOST, CONF_PORT
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers.service_info.dhcp import DhcpServiceInfo
import pytest

from custom_components.phoenix_charx.const import (
    CONF_CURRENT_LIMIT,
    CONF_RESTORE_SETTINGS,
    CONF_UNIT_ID,
    CONF_WATCHDOG_CURRENT,
    CONF_WATCHDOG_ENABLED,
    CONF_WATCHDOG_TIMEOUT,
    DOMAIN,
)

from .common import MockConfigEntry
from .fake_charx import MAC_ETH0, MAC_ETH1, FakeCharx

DHCP = DhcpServiceInfo(ip="127.0.0.1", hostname="ev3000", macaddress="a8741d000001")


@pytest.fixture
def setup_entry() -> Iterator[AsyncMock]:
    """Do not set up the entry that is created."""
    with patch(
        "custom_components.phoenix_charx.async_setup_entry", return_value=True
    ) as mock:
        yield mock


@pytest.fixture
def default_port(charx: FakeCharx) -> Iterator[None]:
    """Pretend that the fake controller listens on port 502."""
    with patch("custom_components.phoenix_charx.config_flow.DEFAULT_PORT", charx.port):
        yield


def user_input(charx: FakeCharx, host: str = "127.0.0.1") -> dict[str, object]:
    """Return what a user would enter."""
    return {CONF_HOST: host, CONF_PORT: charx.port, CONF_UNIT_ID: 1}


async def test_user(
    hass: HomeAssistant, charx: FakeCharx, setup_entry: AsyncMock
) -> None:
    """Test adding a controller by hand."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "controller"

    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input(charx, " 127.0.0.1 ")
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "CHARX SEC-3000"
    assert result["data"] == user_input(charx)
    assert result["result"].unique_id == MAC_ETH0
    assert charx.writes == []
    assert len(setup_entry.mock_calls) == 1


@pytest.mark.parametrize(
    ("break_it", "repair_it", "error"),
    [
        (
            lambda c: setattr(c, "silent", True),
            lambda c: setattr(c, "silent", False),
            "cannot_connect",
        ),
        (
            lambda c: c.refuse.add(100),
            lambda c: c.refuse.clear(),
            "not_supported",
        ),
        (
            lambda c: c.set_text(100, "", 10),
            lambda c: c.set_text(100, "ev3000", 10),
            "not_supported",
        ),
        (
            lambda c: [c.set_words(a, bytes(6)) for a in (115, 118)],
            lambda c: c.set_words(118, bytes.fromhex(MAC_ETH1.replace(":", ""))),
            "not_supported",
        ),
        (
            lambda c: c.remove_point(1),
            lambda c: c.add_point(1, "AB12CD", count=False),
            "no_charging_points",
        ),
    ],
)
@pytest.mark.usefixtures("setup_entry")
async def test_user_errors(
    hass: HomeAssistant, charx: FakeCharx, break_it, repair_it, error: str
) -> None:
    """Test that the user can try again after every error."""
    break_it(charx)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=user_input(charx)
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    repair_it(charx)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input(charx)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("setup_entry")
async def test_user_unexpected_error(hass: HomeAssistant, charx: FakeCharx) -> None:
    """Test that a bug does not break the flow."""
    with patch(
        "custom_components.phoenix_charx.config_flow.CharxClient.get_controller",
        side_effect=RuntimeError,
    ):
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_USER}, data=user_input(charx)
        )
    assert result["errors"] == {"base": "unknown"}
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input(charx)
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY


@pytest.mark.usefixtures("setup_entry")
async def test_user_already_configured(
    hass: HomeAssistant, charx: FakeCharx, entry: MockConfigEntry
) -> None:
    """Test that adding a known controller only updates its address."""
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_HOST: "192.0.2.1"}
    )
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_USER}, data=user_input(charx)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"
    assert entry.data[CONF_HOST] == "127.0.0.1"


@pytest.mark.usefixtures("default_port", "setup_entry")
async def test_dhcp(hass: HomeAssistant, charx: FakeCharx) -> None:
    """Test adding a controller that was discovered."""
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP
    )
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "discovery_confirm"

    result = await hass.config_entries.flow.async_configure(result["flow_id"], {})
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["data"] == user_input(charx)
    assert result["result"].unique_id == MAC_ETH0


@pytest.mark.usefixtures("default_port", "setup_entry")
async def test_dhcp_other_device(hass: HomeAssistant, charx: FakeCharx) -> None:
    """Test that other Phoenix Contact devices are not offered to the user."""
    charx.refuse.add(100)
    result = await hass.config_entries.flow.async_init(
        DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "not_supported"


@pytest.mark.usefixtures("default_port", "setup_entry")
async def test_dhcp_updates_address(
    hass: HomeAssistant, entry: MockConfigEntry
) -> None:
    """Test that a known controller is found again at its new address."""
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_HOST: "192.0.2.1"}
    )
    for _ in range(2):  # The second time, the address is already known
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": SOURCE_DHCP}, data=DHCP
        )
        assert result["type"] is FlowResultType.ABORT
        assert result["reason"] == "already_configured"
        assert entry.data[CONF_HOST] == "127.0.0.1"


@pytest.mark.usefixtures("setup_entry")
async def test_reconfigure(
    hass: HomeAssistant, charx: FakeCharx, entry: MockConfigEntry
) -> None:
    """Test changing the address, including the recovery from an error."""
    hass.config_entries.async_update_entry(
        entry, data={**entry.data, CONF_HOST: "192.0.2.1"}
    )
    result = await entry.start_reconfigure_flow(hass)
    assert result["step_id"] == "reconfigure"

    charx.silent = True
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input(charx)
    )
    assert result["errors"] == {"base": "cannot_connect"}

    charx.silent = False
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input(charx)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reconfigure_successful"
    assert entry.data == user_input(charx)


async def test_reconfigure_another_device(
    hass: HomeAssistant, charx: FakeCharx, entry: MockConfigEntry
) -> None:
    """Test that an entry cannot be pointed at another controller."""
    charx.set_words(115, bytes.fromhex("a8741dffffff"))
    result = await entry.start_reconfigure_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], user_input(charx)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "another_device"


async def test_options(
    hass: HomeAssistant, charx: FakeCharx, loaded: MockConfigEntry
) -> None:
    """Test that the options are checked, and applied right away."""
    result = await hass.config_entries.options.async_init(loaded.entry_id)
    assert result["step_id"] == "init"

    options = {
        CONF_CURRENT_LIMIT: 13,
        CONF_RESTORE_SETTINGS: True,
        CONF_WATCHDOG_ENABLED: True,
        CONF_WATCHDOG_CURRENT: 16,
        CONF_WATCHDOG_TIMEOUT: 90,
    }
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], options
    )
    assert result["errors"] == {CONF_WATCHDOG_CURRENT: "above_current_limit"}

    options[CONF_WATCHDOG_CURRENT] = 6
    result = await hass.config_entries.options.async_configure(
        result["flow_id"], options
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    await hass.async_block_till_done()
    assert loaded.options == options
    assert hass.states.get("number.charx_sec_3000_charging_current").attributes[
        "max"
    ] == (13)
    assert charx.registers[1306] == 6
    assert charx.registers[1307] == 90
