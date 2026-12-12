# Phoenix Contact CHARX for Home Assistant

Monitor and control your EV charger from Home Assistant. This integration is made for [**e-RS**](https://e-rs.be/) chargers, and works with all chargers that have a Phoenix Contact **CHARX SEC-3xxx** charging controller inside, whatever the brand.

Everything runs locally over Modbus/TCP: no cloud, no account, no MQTT broker.

- Charging status in plain words: *waiting for release*, *waiting for vehicle*, *charging*, and so on
- Power, current and voltage per phase, and a meter reading for the Energy dashboard
- Set the charging current, and start or stop charging
- **Solar charging**: only with surplus, or at least the minimum current and faster when the sun shines
- Optional **grid limit**: charges slower when the rest of the house uses a lot of power
- Optional **watchdog**: the charger lowers the current by itself when Home Assistant goes down
- Finds all charging points by itself, including modules that are added later
- English and Dutch

> [!NOTE]
> This is an independent community project. It is not an official integration of e-RS or Phoenix Contact, and they do not provide support for it. Product and company names belong to their owners.

## Supported devices

This integration is made for the chargers of [e-RS](https://e-rs.be/), which use CHARX controllers. Because it talks to the controller itself, it is not tied to one brand of charger.

| Device | Status |
| --- | --- |
| e-RS charger with a CHARX SEC-3000 | Firmware 1.9.1: reading, charging current, start/stop and the watchdog timer tested on a real charger, but not yet with a vehicle connected. Firmware 1.9.5: reading tested. |
| CHARX SEC-3050, SEC-3100, SEC-3150 | Same register map according to the manual, not tested yet |
| CHARX SEC-1000 extension modules | Through the SEC-3xxx they are attached to, not tested yet |
| Chargers of any brand with a CHARX SEC-3xxx inside | Should work, not tested yet |

Not supported: the older EV Charge Control series (such as EM-CP-PP-ETH and EV-CC-AC1-M3), and CHARX DC charging controllers.

Does it work on a controller that is not tested yet? Please [open an issue](https://github.com/Modokodorodo/ha-phoenix-charx/issues) so it can be added to this table.

## Before you start

Check these settings in the web interface of the charger:

1. **System Control > Status**: the Modbus server is running.
2. **Network > Port Sharing**: port **502** is open.
3. Only if you want to start and stop charging from Home Assistant: set **Release Mode** of the charging point to **Modbus**. The charging current and all sensors work in every release mode.

Restart the Modbus server, or the controller, after changing any of these.

> [!WARNING]
> Modbus has no password. Everyone who can reach port 502 can control your charger. Never open this port to the internet, and keep the firmware of the charger up to date: versions 1.9.1 and 1.9.5 fix security problems.

<!-- ha-marketplace:exclude-start -->
## Installation

This integration needs Home Assistant 2026.10 or newer.

1. Open the Marketplace (or HACS on older versions) and add `https://github.com/Modokodorodo/ha-phoenix-charx` as a custom repository of type *Integration*.
2. Download **Phoenix Contact CHARX**, and restart Home Assistant if it asks you to.

To install it by hand, copy `custom_components/phoenix_charx` to the `custom_components` folder of your configuration, and restart Home Assistant.
<!-- ha-marketplace:exclude-end -->

## Configuration

[![Start setting up the integration.](https://my.home-assistant.io/badges/config_flow_start.svg)](https://my.home-assistant.io/redirect/config_flow_start/?domain=phoenix_charx)

Or go to **Settings > Devices & services > Add integration** and search for *Phoenix Contact CHARX*. Once the integration is installed, controllers can also be discovered on your network.

| Field | Meaning |
| --- | --- |
| Host | IP address or hostname of the controller |
| Port | Modbus/TCP port, normally 502 |
| Modbus unit ID | Modbus address, normally 1 |

### Options

| Option | Default | Meaning |
| --- | --- | --- |
| Current limit | Empty | Highest current that can be set from Home Assistant. The limit configured in the charger always applies as well. |
| Grid power sensor | Empty | Needed for [solar charging](#solar-charging) and the [grid limit](#grid-limit). The sensor of your Energy dashboard is filled in, if there is one. |
| Grid export sensor | Empty | For meters with a separate sensor for the power that you return to the grid |
| Restore settings after the charger restarts | Off | See [Restoring settings](#restoring-settings). |
| Use the watchdog | Off | See [Watchdog](#watchdog). |
| Watchdog fallback current | 6 A | Charging current after the watchdog expires |
| Watchdog timeout | 120 s | How long Home Assistant can be unreachable |

## Entities

The charger is one device. Every extra charging point, such as a CHARX SEC-1000 module, is a device of its own below it. Entities marked with * are disabled by default.

| Entity | Type | Notes |
| --- | --- | --- |
| Charging current | Number | Maximum current the vehicle may use, from 6 A up to the limit of the charger |
| Allow charging | Switch | Needs release mode *Modbus* |
| In service* | Switch | Takes the charging point out of service. Needs release mode *Modbus*. |
| Limit grid power, Grid power limit | Switch, number | Only with a grid power sensor. See [Grid limit](#grid-limit). |
| Charging mode | Select | Only with a grid power sensor. See [Solar charging](#solar-charging). |
| Charging limited | Binary sensor | On while the charger allows less than you want, because of solar charging or the grid limit |
| Reverse energy meter | Switch | See [Reversed energy meter](#reversed-energy-meter) |
| Unlock connector | Button | Only for charging points with a socket |
| Status | Sensor | See [Charging status](#charging-status) |
| Power, Current L1–L3, Voltage L1–L3 | Sensor | L2 and L3 appear once they carry a voltage |
| Energy | Sensor | Meter reading, for the Energy dashboard |
| Session energy, Charging time, Connected time* | Sensor | Session energy keeps its value until the next session |
| Offered current | Sensor | What the charger currently allows the vehicle to use |
| Error, Release mode | Sensor | All active errors are in the `active_errors` attribute |
| Vehicle, Charging, Problem | Binary sensor | |
| Reactive power*, Apparent power*, PWM duty cycle*, Cable capacity*, IEC 61851 state* | Sensor | |
| Last RFID card*, Vehicle ID* | Sensor | These can identify a person |

Measurements need an energy meter that is configured in the charger. With more than one charging point, the controller also has sensors for the total power and the number of charging points in use.

### Charging status

| Status | IEC 61851 | Meaning |
| --- | --- | --- |
| Not connected | A1, A2 | No vehicle |
| Waiting for release | B1 | Connected, but the charger does not allow charging |
| Waiting for vehicle | B2 | The charger is ready, but the vehicle does not ask for power. It is full, or it has a schedule. |
| Paused by charger | C1, D1 | The vehicle wants to charge, but the charger paused |
| Charging | C2, D2 | |
| Error | E0 | |
| Out of service | F0 | |
| Initializing | IN | |

## Watchdog

When solar charging, the grid limit or an automation changes the charging current, the last value stays active if Home Assistant crashes. With the watchdog on, the integration keeps telling the charger that Home Assistant is alive. When that stops, the charger switches to the fallback current by itself.

- The watchdog keeps running when Home Assistant stops or restarts. Choose a timeout that is longer than a normal restart if you do not want it to expire each time.
- Disabling, reloading or removing the integration switches the watchdog off. Reloading switches it on again right away.
- While the fallback is active, *Charging current* still shows the value that was set before. The charger does not report that it fell back.
- Do not use it together with another system that manages the same watchdog.

The watchdog only limits the charging current. It does not replace a circuit breaker, or the load management of the charger.

## Solar charging

Choose a **grid power sensor** in the options of the integration. This is the power that your whole house uses, including the charger, from your electricity meter. It has to be positive when you use power.

- If it becomes negative when you return power to the grid, that is all.
- If your meter has a separate sensor for the power that you return, also choose that one as **grid export sensor**. Without it, solar charging does not work.

Then choose a **Charging mode** on the device page:

| Mode | What it does |
| --- | --- |
| Fast | Charges with the current that you set |
| Minimum + solar | Always charges with at least 6 A, and faster when there is enough surplus |
| Solar only | Only charges with surplus. Needs release mode *Modbus*, otherwise charging continues with 6 A. |

- The charging standard does not allow less than 6 A. That is about 1.4 kW on one phase, and 4.1 kW on three phases.
- *Solar only* starts after there was enough surplus for five minutes, and stops after there was too little for three minutes. During a cloud it can use some power from the grid.
- *Charging current* and *Allow charging* keep showing **what you want**. Solar charging never goes above that, and does not start while *Allow charging* is off. *Offered current* shows what the vehicle gets.
- A home battery also wants the surplus. Which one gets it first depends on the battery.
- If the sensor has no value for a minute, charging continues with 6 A. *Solar only* then stops three minutes later.
- Do not use it together with another system that controls the current, such as evcc or your own automations.

Automations can change the mode, for example to *Fast* when the price is low:

```yaml
actions:
  - action: select.select_option
    target:
      entity_id: select.charx_sec_3000_charging_mode
    data:
      option: fast # or minimum_solar, solar
```

Solar charging has been tested with a simulated house and vehicle, but not with a real one yet.

## Grid limit

The grid limit keeps the power that your house takes from the grid below a value that you choose. That is useful with a capacity tariff, where your highest peak determines the price, or with a small grid connection.

1. Choose a **grid power sensor** in the options, see [Solar charging](#solar-charging).
2. Set **Grid power limit** on the device page.
3. Turn on **Limit grid power**.

How it works:

- The charging current goes down right away when the house uses more, and goes up again after there was room for 30 seconds.
- If there is not even room for 6 A for a minute, charging pauses. It continues after there was room for five minutes. Pausing needs release mode *Modbus*. In other modes, charging continues with 6 A.
- It can be combined with every charging mode. *Charging current* and *Allow charging* keep showing what you want.
- Vehicles that charge at the same time share the power equally.
- If the sensor has no value for a minute, vehicles charge with at most 6 A.
- All phases are added up. The limit does not protect a single phase.

Also turn on the [watchdog](#watchdog), so the charger lowers the current if Home Assistant stops. Do not use the grid limit together with another system that controls the current, such as evcc or your own automations.

> [!IMPORTANT]
> The grid limit reacts within seconds, not immediately, and depends on your network and Home Assistant. It helps to avoid peaks. It does not replace a circuit breaker.

This has been tested with a simulated house and vehicle, but not with a real one yet.

## Restoring settings

Normally, a charger remembers its charging current and charging release when it restarts. A SEC-3000 with firmware 1.9.5 does. After the update to that firmware they were lost, though, and a vehicle then does not charge until somebody notices. With *Restore settings after the charger restarts* on, the integration sets both to the last values it saw. It also does this when Home Assistant was off at the same time, such as after a power failure.

- It only acts when the charger was unreachable and comes back with a current of 0 A or 80 A, which is what a reset leaves behind. Other changes are respected.
- If you had stopped charging, it stays stopped.
- The release is only restored in release mode *Modbus*.
- Charging can start again by itself, if it was allowed before the restart.
- Leave it off if another system, such as evcc, already restores these settings.

Restoring lost settings has only been tested with a simulated charger.

## Reversed energy meter

An energy meter that is installed in reverse shows a charging vehicle as a vehicle that delivers power: *Power* is negative. Turn on *Reverse energy meter*, under *Configuration* on the device page, to correct this in Home Assistant. Every charging point has its own switch.

- It corrects the power and the current, and the total power of several charging points.
- **The energy may not increase.** Meters usually count both directions separately, and Modbus only offers one counter. If *Energy* does not change while a vehicle is charging, create an [Integral helper](https://www.home-assistant.io/integrations/integration/) that uses *Power*, and use that in the Energy dashboard.
- Nothing changes in the charger itself. Its load management, dashboard and OCPP backend still get the wrong values, so it is better to have an installer correct the wiring.

This has only been tested with a simulated meter.

## Examples

Tell me when the car is done:

```yaml
alias: Car has finished charging
triggers:
  - trigger: state
    entity_id: sensor.charx_sec_3000_status
    from: charging
    to: waiting_for_vehicle
    for: "00:05:00"
actions:
  - action: notify.notify
    data:
      message: >
        The car is done. It used
        {{ states('sensor.charx_sec_3000_session_energy') }} kWh.
```

## How data is updated

The controller is read every 5 seconds. Settings that rarely change, such as the release mode, are read once a minute. To use your own schedule, turn off polling in the system options of the integration and use the `homeassistant.update_entity` action. **Do not do this with the watchdog on**, because the watchdog is restarted during an update.

## Known limitations

- Starting and stopping is not possible when an OCPP backend, an allowlist or the dashboard of the charger decides about charging.
- The state of charge of the vehicle is not available. The controller has registers for it, but they always return 0 according to the manual.
- Switching between one and three phases is not possible over Modbus.
- Restarting the controller is not possible. Phoenix Contact removed this from Modbus in firmware 1.9.1, because it was a security problem (CVE-2026-44107).
- Modbus start registers have to be automatic (-1), or a multiple of 1000.

## Troubleshooting

**Failed to connect.** Check the settings in [Before you start](#before-you-start). Newer firmware can have port 502 closed until you open it.

**"This only works when the release mode … is set to Modbus".** Something else decides about charging. Change the release mode in the web interface of the charger. With an OCPP backend you probably want to leave it as it is, and only change the charging current.

**No power or energy sensors.** No energy meter is configured for the charging point in the web interface of the charger.

**The power is negative while the car is charging.** See [Reversed energy meter](#reversed-energy-meter).

**Not all charging points are found.** When one charging point has a Modbus start register that was set by hand, all of them need one.

**The car does not charge after the charger restarted or was updated.** Check *Allow charging* and *Charging current*. After an update to firmware 1.9.5, the charging release was off and the current was at its highest value. The option [Restore settings after the charger restarts](#restoring-settings) can do this for you.

**The charging current changes back.** Another system is also writing to the charger, such as load management, evcc or an old `modbus:` configuration in YAML. Let only one of them control the current.

For everything else, turn on debug logging on the integration page, download the diagnostics and [open an issue](https://github.com/Modokodorodo/ha-phoenix-charx/issues).

## Moving from a YAML `modbus:` configuration

1. Remove the old `modbus:` and `template:` configuration of the charger, and restart Home Assistant.
2. Add this integration.
3. To keep your history and automations, rename the new entities to the entity IDs of the old ones.

## Removing the integration

Go to **Settings > Devices & services > Phoenix Contact CHARX**, open the menu of the entry and select **Delete**. Then remove the download from the Marketplace. The last charging current stays active in the charger.

## More information

- [Register map](docs/REGISTERS.md)
- [Research: what the controllers offer, and why this integration works the way it does](docs/RESEARCH.md)
- [Opportunities: ideas for later versions](docs/OPPORTUNITIES.md)
- [Quality scale](docs/QUALITY_SCALE.md)
- [Contributing](CONTRIBUTING.md)

Licensed under the [MIT license](LICENSE).
