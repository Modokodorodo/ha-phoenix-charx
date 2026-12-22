"""What the REST interface of the controller offers without a login."""

from typing import Any

import aiohttp
from yarl import URL

from .exceptions import CharxConnectionError, CharxRequestError

CHARGING_POINTS_PATH = "/api/v1.0/charging-points"
TIMEOUT = aiohttp.ClientTimeout(total=5)


async def get_point_names(session: aiohttp.ClientSession, host: str) -> dict[str, str]:
    """Return the names of the charging points, by UID, as the dashboard shows them.

    The server lists the charging points of its clients too, and keeps the ones
    that were removed. Firmware 1.6.3 answers without a login. Firmware 1.9.1 and
    newer want a login for every request, and refuse.
    """
    url = URL.build(scheme="http", host=host, path=CHARGING_POINTS_PATH)
    try:
        async with session.get(url, timeout=TIMEOUT, allow_redirects=False) as response:
            if response.status != 200:
                raise CharxRequestError(
                    f"Reading the names was refused: HTTP {response.status}"
                )
            data = await response.json(content_type=None)
    except (aiohttp.ClientError, TimeoutError) as err:
        raise CharxConnectionError(f"Reading the names failed: {err!r}") from err
    except ValueError as err:
        raise CharxRequestError(f"The names are not valid JSON: {err}") from err
    return _parse_names(data)


def _parse_names(data: Any) -> dict[str, str]:
    points = data.get("charging_points") if isinstance(data, dict) else None
    if not isinstance(points, dict):
        raise CharxRequestError("The answer has no charging points")
    names: dict[str, str] = {}
    for point in points.values():
        if not isinstance(point, dict):
            continue
        uid = point.get("charging_controller_device_uid")
        name = point.get("charging_point_name")
        if isinstance(uid, str) and uid and isinstance(name, str) and name.strip():
            names[uid] = name.strip()
    return names
