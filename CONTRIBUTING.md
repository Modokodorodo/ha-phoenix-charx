# Contributing

Reports from controllers that are not in the list of supported devices are very welcome. Please attach the diagnostics file.

## Development

You need Python 3.14 and [uv](https://docs.astral.sh/uv/).

```bash
uv venv --python 3.14
uv pip install -r requirements_test.txt
uv run --no-project pytest --cov -p pytest_homeassistant
uv run --no-project ruff check . && uv run --no-project ruff format --check .
uv run --no-project mypy
```

You do not need a charger. The tests use [a fake controller](tests/fake_charx.py), which is a real Modbus/TCP server that copies the register values and the quirks of a real charger.

To test against the oldest supported Home Assistant, install `requirements_test_min.txt` in a separate environment.

## Structure

| Path | Purpose |
| --- | --- |
| `charx/` | Modbus client. Does not import Home Assistant, so it can become a separate library. |
| `charx/const.py` | Register map |
| `coordinator.py` | Polling, discovery of charging points, and the watchdog |
| `load_management.py` | What every charging point may use, for all controllers together |
| `allocation.py` | Dividing the power between vehicles. Does not import Home Assistant. |
| `entity.py` | Base entities, and adding entities when they become available |
| `sensor.py`, `number.py`, … | Entity descriptions |

All paths are in `custom_components/phoenix_charx`.

## Rules

- **Never write to the charger during setup or an update**, except for what the user turned on: the watchdog, restoring settings and load management.
- Never write a current below 6 A or above 80 A, because the controller then withdraws the charging release. The only exception is `CharxClient.pause()`, which does that on purpose.
- Write two different values to restart the watchdog. The controller ignores a repeated value.
- Do not trust zeros. Registers that are not assigned read as 0 instead of returning an error.
- Base unique IDs on the MAC address and the UID of the charging controller, never on the IP address or the number of the charging point.
- Add texts to all files in `translations/`.
- Say in the pull request if you tested on a real charger, and on which model and firmware.

## Releasing

1. Update the version in `manifest.json` and `pyproject.toml`, and update `CHANGELOG.md`.
2. Publish a GitHub release with a tag that equals the version, such as `0.1.0`. Only pushing a tag is not enough.
