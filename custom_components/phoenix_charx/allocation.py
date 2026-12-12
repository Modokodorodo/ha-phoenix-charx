"""Divide the available power between charging points."""

from collections.abc import Iterable, Sequence
from dataclasses import dataclass
from enum import StrEnum

from .charx import MIN_CURRENT


class ChargingMode(StrEnum):
    """Where the power for charging may come from."""

    FAST = "fast"
    MINIMUM_SOLAR = "minimum_solar"
    SOLAR = "solar"


@dataclass(frozen=True, kw_only=True)
class Request:
    """What a charging point would use if there is enough power."""

    uid: str
    power_per_ampere: float
    needed: int
    """Current that the vehicle really uses, with some room to use more."""
    wanted: int
    """Current that the user allows."""
    highest: int
    """Current that the charging point can handle."""
    mode: ChargingMode
    has_priority: bool


def divide(
    requests: Sequence[Request],
    grid: float,
    surplus: float,
    *,
    are_running: bool = False,
) -> dict[str, int]:
    """Return the current for every request, or 0 when there is no room for it.

    Requests with priority come first. The others share what is left equally. When
    there is not enough for the minimum current of all of them, the first ones in
    the sequence are served, because a vehicle cannot charge with less.

    Vehicles that are running cannot be stopped right away, so they always get the
    minimum current, even if that leaves less for a vehicle with priority.

    The surplus is solar power in W that only some modes are restricted to. The
    power from the grid in W is the limit for all of them.
    """
    division = _Division(requests, grid, surplus)
    groups = [
        [request for request in requests if request.has_priority],
        [request for request in requests if not request.has_priority],
    ]
    if are_running:
        for request in requests:
            division.start(request, is_forced=True)
    for group in groups:
        if not are_running:
            for request in group:
                division.start(request)
        division.increase((request, request.needed) for request in group)
    for group in groups:
        division.increase((request, request.wanted) for request in group)
    # Leaves room for a user who wants more.
    division.increase((request, request.highest) for request in requests)
    return division.currents


class _Division:
    """The power that is left while it is being divided."""

    def __init__(
        self, requests: Sequence[Request], grid: float, surplus: float
    ) -> None:
        self.currents = {request.uid: 0 for request in requests}
        self._grid = grid
        # These use their minimum current whether the sun shines or not.
        self._surplus = surplus - sum(
            MIN_CURRENT * request.power_per_ampere
            for request in requests
            if request.mode is ChargingMode.MINIMUM_SOLAR
        )

    def start(self, request: Request, *, is_forced: bool = False) -> None:
        """Give the minimum current."""
        needs_surplus = request.mode is ChargingMode.SOLAR
        self._give(request, MIN_CURRENT, needs_surplus, is_forced)

    def increase(self, targets: Iterable[tuple[Request, int]]) -> None:
        """Give one ampere at a time to everyone below their target."""
        growing = [
            (request, target) for request, target in targets if self._has(request)
        ]
        while growing:
            growing = [
                (request, target)
                for request, target in growing
                if self.currents[request.uid] < target
                and self._give(request, 1, request.mode is not ChargingMode.FAST)
            ]

    def _has(self, request: Request) -> bool:
        return self.currents[request.uid] > 0

    def _give(
        self,
        request: Request,
        current: int,
        needs_surplus: bool,
        is_forced: bool = False,
    ) -> bool:
        power = current * request.power_per_ampere
        if not is_forced and (
            power > self._grid or (needs_surplus and power > self._surplus)
        ):
            return False
        self.currents[request.uid] += current
        self._grid -= power
        if needs_surplus:
            self._surplus -= power
        return True
