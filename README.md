# Phoenix Contact CHARX for Home Assistant

Monitor and control your EV charger from Home Assistant. This integration is made for [**e-RS**](https://e-rs.be/) chargers, and works with all chargers that have a Phoenix Contact **CHARX SEC-3xxx** charging controller inside, whatever the brand.

Everything runs locally over Modbus/TCP: no cloud, no account, no MQTT broker.

- Charging status in plain words: *waiting for release*, *waiting for vehicle*, *charging*, and so on
- Power, current and voltage per phase, and a meter reading for the Energy dashboard
- Set the charging current, and start or stop charging
- **[Load management](#load-management)** for all chargers in a building, also with separate controllers: a limit for the grid power, priority for the vehicle that you choose, and power in reserve for other machines
- **Solar charging**, for each charging point: only with surplus, or at least the minimum current and faster when the sun shines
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
3. Only if Home Assistant has to decide who may charge: set **Release Mode** of the charging point to **Modbus**. **Leave it on OCPP if drivers use a card, or if a backend handles the billing.** The charging current, all sensors and [load management](#chargers-with-ocpp) work in every release mode.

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
| Charging mode, Priority, Charging limited | Select, switch, binary sensor | Only with [load management](#load-management) |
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

When load management or an automation changes the charging current, the last value stays active if Home Assistant crashes. With the watchdog on, the integration keeps telling the charger that Home Assistant is alive. When that stops, the charger switches to the fallback current by itself.

- The watchdog keeps running when Home Assistant stops or restarts. Choose a timeout that is longer than a normal restart if you do not want it to expire each time.
- Disabling, reloading or removing the integration switches the watchdog off. Reloading switches it on again right away.
- While the fallback is active, *Charging current* still shows the value that was set before. The charger does not report that it fell back.
- Do not use it together with another system that manages the same watchdog.

The watchdog only limits the charging current. It does not replace a circuit breaker, or the load management of the charger.

## Load management

Load management divides the power of one building between all your chargers, also when they have separate controllers that do not know each other. With one charger it is useful too, for solar charging or to stay below a limit.

1. Add your chargers to Home Assistant first. Extra controllers behind a *server* are found through that server, so only add the server.
2. Add the integration once more, with **Settings > Devices & services > Add integration**, and choose **Load management for all chargers**.
3. Choose the **grid power sensor**: the power that the whole building uses, including the chargers, from the electricity meter. It has to be positive when you use power. The sensor of your Energy dashboard is filled in, if there is one.
4. If your meter has a separate sensor for the power that you return to the grid, also choose that one as **grid export sensor**. It is not needed if the first sensor becomes negative.

Nothing changes until you set a limit or another charging mode. The settings are in two places:

| Where | Entity | Meaning |
| --- | --- | --- |
| *Load management* | Limit grid power, Grid power limit | See [Grid limit](#grid-limit) |
| | Reserved power | Part of the limit that the chargers leave free, for a machine that starts suddenly |
| | Pause OCPP chargers | See [Chargers with OCPP](#chargers-with-ocpp) |
| | Available for charging, Charging power | What all chargers together may use, and what they use now |
| Every charging point | Charging mode | See [Solar charging](#solar-charging) |
| | Priority | See [Priority](#priority) |
| | Charging limited | On while the vehicle gets less than you want |

*Charging current* and *Allow charging* keep showing **what you want**. A vehicle never gets more than that. *Offered current* shows what it gets.

> [!IMPORTANT]
> Load management in Home Assistant reacts within seconds, not immediately, and depends on your network. It helps to avoid peaks, but **it does not protect a cable or a fuse**. Leave the load management of the chargers on, with the real value of the load circuit fuse, as the safety net below this. Also turn on the [watchdog](#watchdog) of every controller.

Do not use it together with another system that controls the current, such as evcc or automations for the charging current. It adds up all phases, so it does not see that a single phase is overloaded. It has only been tested with simulated chargers and vehicles so far.

### Grid limit

Set **Grid power limit** and turn on **Limit grid power**. That is useful for a capacity tariff, where your highest peak determines the price, or for a small grid connection.

- The current goes down with the next update when the building uses more, and up again after there was room for 30 seconds.
- Vehicles share the power equally. What one of them cannot use goes to the others.
- The charging standard does not allow less than 6 A. That is about 1.4 kW on one phase, and 4.1 kW on three phases. If there is not enough for everyone, the vehicles that arrived first charge, and the others wait for their turn.
- A vehicle is paused after there was too little power for one to three minutes, and continues after there was enough for five minutes. This spares the contactor and the vehicle. Until it is paused, it uses 6 A.
- In release mode *OCPP*, vehicles are only paused if you allow that. Otherwise they continue with 6 A. See [Chargers with OCPP](#chargers-with-ocpp).
- If the sensor has no value for a minute, vehicles charge with at most 6 A.

**Reserved power** keeps a part of the limit free. With a limit of 40 kW and a reserve of 10 kW, the chargers keep the total at or below 30 kW. A machine of 10 kW can then start without a peak. While it runs, the chargers make the reserve free again. If you do not want that, let an automation set the reserve to 0 as long as the machine runs.

### Priority

Turn on **Priority** for a charging point, and its vehicle gets everything that it can use before the others get anything. The others share what is left, or wait.

- It turns off by itself when the vehicle leaves, so the next one does not get priority by accident. You can also turn it on before the vehicle arrives.
- If more vehicles have priority, they share the power equally.
- Priority does not change the charging mode: with *Solar only*, the vehicle gets the surplus first.

### Chargers with OCPP

With OCPP, drivers present a card and the backend decides who may charge. Load management does not change that. It only decides how fast a vehicle charges, which works in every release mode. The same goes for chargers with a local allowlist.

Without further settings, vehicles on these chargers never get less than 6 A. With many vehicles and little power, the total can then be higher than the grid limit. Turn on **Pause OCPP chargers** to let them wait as well:

- The charging current in the controller is set to 0 A. According to the manual, the controller then withdraws the charging release. Charging continues when the current is 6 A or more again. The card does not have to be presented again, as long as the backend keeps the session open.
- Only a vehicle that is charging is paused. A charger without a vehicle always offers 6 A, so it accepts a card as usual.
- **Turn on the [watchdog](#watchdog) too.** If Home Assistant stops while a vehicle is paused, the current stays at 0 A, and nobody can charge there until Home Assistant is back. The watchdog should then allow the fallback current.

> [!WARNING]
> **Test this with one charger and one vehicle first**, and check the session and the invoice in your backend. evcc pauses CHARX chargers in the same way, but Veton, which builds chargers with these controllers, [advises against it](https://github.com/Veton-ev/Veton-EMS-Integration/blob/main/docs/ems-integration.md), because a value of 0 that is left behind blocks the charger. In this integration it has only been tested with simulated chargers. If your backend ends the session, or asks money for a vehicle that is connected but does not charge, leave it off.

### Solar charging

Every charging point has its own **Charging mode**:

| Mode | What it does |
| --- | --- |
| Fast | Charges with the current that you set |
| Minimum + solar | Always charges with at least 6 A, and faster when there is enough surplus |
| Solar only | Only charges with surplus. With OCPP, this needs [Pause OCPP chargers](#chargers-with-ocpp), otherwise charging continues with 6 A. |

- *Solar only* starts after there was enough surplus for five minutes, and stops after there was too little for three minutes. During a cloud it can use some power from the grid.
- The surplus is what is left after the building and the vehicles in *Fast* mode.
- The grid limit also applies to every mode.
- A home battery also wants the surplus. Which one gets it first depends on the battery.
- If the sensor has no value for a minute, charging continues with 6 A. *Solar only* then stops three minutes later.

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

Give a vehicle priority when its driver uses a certain RFID card. Enable the *Last RFID card* sensor first:

```yaml
alias: Priority for the service van
triggers:
  - trigger: state
    entity_id: sensor.charx_sec_3000_last_rfid_card
    to: "0123ABCD"
actions:
  - action: switch.turn_on
    target:
      entity_id: switch.charx_sec_3000_priority
```

Use the reserve for charging while the machine that it is for already runs:

```yaml
alias: Reserve power for the machine
triggers:
  - trigger: state
    entity_id: binary_sensor.machine_running
    to: ["on", "off"]
actions:
  - action: number.set_value
    target:
      entity_id: number.load_management_reserved_power
    data:
      value: "{{ 0 if is_state('binary_sensor.machine_running', 'on') else 10 }}"
```

## How data is updated

The controller is read every 5 seconds. Settings that rarely change, such as the release mode, are read once a minute. To use your own schedule, turn off polling in the system options of the integration and use the `homeassistant.update_entity` action. **Do not do this with the watchdog on**, because the watchdog is restarted during an update.

## Known limitations

- *Allow charging* does not work when an OCPP backend, an allowlist or the dashboard of the charger decides about charging.
- The state of charge of the vehicle is not available. The controller has registers for it, but they always return 0 according to the manual.
- Switching between one and three phases is not possible over Modbus.
- Restarting the controller is not possible. Phoenix Contact removed this from Modbus in firmware 1.9.1, because it was a security problem (CVE-2026-44107).
- There is one load management for all chargers in Home Assistant, so they have to be in the same building.
- Modbus start registers have to be automatic (-1), or a multiple of 1000.

## Troubleshooting

**Failed to connect.** Check the settings in [Before you start](#before-you-start). Newer firmware can have port 502 closed until you open it.

**"This only works when the release mode … is set to Modbus".** Something else decides about charging. Change the release mode in the web interface of the charger. With an OCPP backend you probably want to leave it as it is, and only change the charging current.

**No power or energy sensors.** No energy meter is configured for the charging point in the web interface of the charger.

**The power is negative while the car is charging.** See [Reversed energy meter](#reversed-energy-meter).

**Not all charging points are found.** When one charging point has a Modbus start register that was set by hand, all of them need one.

**The car does not charge after the charger restarted or was updated.** Check *Allow charging* and *Charging current*. After an update to firmware 1.9.5, the charging release was off and the current was at its highest value. The option [Restore settings after the charger restarts](#restoring-settings) can do this for you.

**The vehicle charges slower than *Charging current*.** If *Charging limited* is on, the [load management](#load-management) does this. Otherwise it can be the load management of the charger itself, or the vehicle.

**The charging current changes back.** Another system is also writing to the charger, such as evcc or an old `modbus:` configuration in YAML. Let only one of them control the current.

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
