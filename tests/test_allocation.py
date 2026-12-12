"""Tests for dividing power."""

from math import inf
import random

import pytest

from custom_components.phoenix_charx.allocation import ChargingMode, Request, divide

THREE_PHASES = 690.0
ONE_PHASE = 230.0


def request(uid: str, **changes: object) -> Request:
    """Return a vehicle that wants 16 A on three phases."""
    values: dict[str, object] = {
        "power_per_ampere": THREE_PHASES,
        "needed": 16,
        "wanted": 16,
        "highest": 16,
        "mode": ChargingMode.FAST,
        "has_priority": False,
    }
    return Request(uid=uid, **(values | changes))


@pytest.mark.parametrize(
    ("requests", "grid", "surplus", "expected"),
    [
        # Everything fits, also without a limit.
        ([request("a"), request("b")], 30_000, inf, [16, 16]),
        ([request("a"), request("b")], inf, inf, [16, 16]),
        # Shared equally.
        ([request("a"), request("b")], 13_800, inf, [10, 10]),
        # A vehicle on one phase cannot use what the other one gets.
        (
            [request("a"), request("b", power_per_ampere=ONE_PHASE)],
            13_800,
            inf,
            [15, 15],
        ),
        # Too little for both: the first one charges.
        ([request("a"), request("b")], 6_900, inf, [10, 0]),
        ([request("a"), request("b")], 1_000, inf, [0, 0]),
        # Priority goes before everything else.
        ([request("a"), request("b", has_priority=True)], 13_800, inf, [0, 16]),
        ([request("a"), request("b", has_priority=True)], 16_560, inf, [8, 16]),
        # The vehicle with priority does not use everything that it may.
        (
            [request("a"), request("b", has_priority=True, needed=10)],
            13_800,
            inf,
            [10, 10],
        ),
        (
            [request("a"), request("b", has_priority=True, needed=10)],
            20_700,
            inf,
            [16, 14],
        ),
        # Only solar charging is limited by the sun.
        (
            [request("a"), request("b", mode=ChargingMode.SOLAR)],
            inf,
            6_900,
            [16, 10],
        ),
        ([request("a", mode=ChargingMode.SOLAR)], inf, 3_000, [0]),
        ([request("a", mode=ChargingMode.MINIMUM_SOLAR)], inf, 3_000, [6]),
        ([request("a", mode=ChargingMode.MINIMUM_SOLAR)], inf, 6_900, [10]),
        ([request("a", mode=ChargingMode.MINIMUM_SOLAR)], 3_000, 6_900, [0]),
        # The minimum of one vehicle is not sun for the other one.
        (
            [
                request("a", mode=ChargingMode.SOLAR),
                request("b", mode=ChargingMode.MINIMUM_SOLAR),
            ],
            inf,
            6_900,
            [0, 10],
        ),
    ],
)
def test_divide(
    requests: list[Request], grid: float, surplus: float, expected: list[int]
) -> None:
    """Test who gets what."""
    assert list(divide(requests, grid, surplus).values()) == expected


def test_running_vehicles_keep_the_minimum() -> None:
    """Test that stopping a vehicle is not decided here."""
    requests = [request("a"), request("b", has_priority=True)]
    assert divide(requests, 13_800, inf, are_running=True) == {"a": 6, "b": 14}
    assert divide(requests, 1_000, inf, are_running=True) == {"a": 6, "b": 6}


def test_total_never_exceeds_the_power() -> None:
    """Test many combinations."""
    rng = random.Random(1)
    for _ in range(500):
        requests = [
            request(
                str(number),
                power_per_ampere=rng.choice([ONE_PHASE, THREE_PHASES]),
                needed=rng.randint(6, 16),
                wanted=rng.choice([16, 32]),
                highest=32,
                mode=rng.choice(list(ChargingMode)),
                has_priority=rng.random() < 0.3,
            )
            for number in range(rng.randint(1, 8))
        ]
        grid = rng.uniform(0, 60_000)
        result = divide(requests, grid, rng.uniform(-5_000, 40_000))
        assert sum(result[r.uid] * r.power_per_ampere for r in requests) <= grid
        assert all(current == 0 or 6 <= current <= 32 for current in result.values())
