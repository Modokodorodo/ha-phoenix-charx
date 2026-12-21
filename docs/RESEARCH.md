# Research

What CHARX SEC-3xxx controllers offer, what already exists, what it takes to publish an integration, and which choices followed from that. Written in December 2026.

## Summary

- **Modbus/TCP is the right basis.** It is the only interface that is fully documented in the public manual, supports both reading and control, and has a watchdog.
- **New integrations belong in the Marketplace.** Since 1 December 2026, Home Assistant Core does not accept new integrations from contributors.
- **Two comparable integrations exist.** Neither combines all charging points in one entry, a watchdog and automatic discovery.

## Interfaces of the controller

| Interface | Read | Control | Documentation | Remarks |
| --- | --- | --- | --- | --- |
| Modbus/TCP, port 502 | Yes | Yes | Complete, in the manual | No authentication |
| MQTT, port 8883 | Yes | No | Separate document from Phoenix Contact | The controller is the broker. Push instead of polling, and more values, such as the temperature and ISO 15118 data. Encrypted, with a login. Writing is not allowed. |
| REST | Yes | Yes | OpenAPI files from Phoenix Contact | Also reaches settings. Every request needs a login since firmware 1.9.1. |
| OCPP 1.6J | Yes | Yes | In the manual | For a backend. Home Assistant could be one, through the separate OCPP integration. |

MQTT looks attractive because it is push, but it cannot control anything, so Modbus would still be needed. MQTT and REST both changed in firmware 1.9.1: that version added the login to fix security problems. An integration that uses them has to deal with both situations, or require new firmware.

## What already exists

| Project | Approach | Difference with this integration |
| --- | --- | --- |
| [ha-charx3100](https://github.com/wilcostienezen/ha-charx3100) (MIT) | Modbus, one entry for all charging points | For the SEC-3100. Writes the last settings back after a reset of the controller. No watchdog, discovery or tests. |
| [HA-Veton](https://github.com/Veton-ev/HA-Veton) (MIT) | Modbus, one entry per charging point | For Veton chargers. Always turns on the watchdog. Adds its own dashboard and a session log. |
| [evcc](https://github.com/evcc-io/evcc/blob/master/charger/phoenix-charx.go) (MIT) | Modbus | A complete energy manager. Also used for LadeFoxx and Veton chargers. |

No code was copied. These projects were used to compare the interpretation of the registers, and they agree with the manual.

## Publishing

- **Core** is closed for new integrations, except for the ones the project invites. Widely used Marketplace integrations can be invited. See [the announcement](https://contributors.home-assistant.io/blog/2026/12/01/new-integrations-go-to-the-marketplace/).
- **The Marketplace** is built into Home Assistant since 2026.11. It uses the HACS catalog.

[Requirements of the catalog](https://www.hacs.xyz/docs/publish/include/):

| Requirement | Status |
| --- | --- |
| Public GitHub repository with a description, topics and issues enabled | To do when the repository is created |
| One integration in `custom_components/`, `hacs.json`, README | Done |
| Manifest with `version`, `documentation`, `issue_tracker` and `codeowners` | Done |
| `brand/icon.png` | Done, with original artwork because the logo of Phoenix Contact is a trademark |
| License that is approved by the OSI | Done, MIT |
| HACS action and hassfest pass without exceptions | Workflow is ready, runs on GitHub |
| At least one full release | To do |
| Pull request to `hacs/default`, by the owner or a major contributor | To do. The review can take months. Until then, users can add the repository by hand. |

The catalog does not accept alpha or beta software, so control and the watchdog should first be tested with a vehicle.

## Design choices

**One entry per controller.** The head controller gives access to all charging points, so the user only has to enter one address.

**One charger is one device.** Technically, a SEC-3xxx is a head controller plus one charging point. Two devices would look like two chargers, so the integration shows them as one. Extra charging points are separate devices below it. The built-in charging point is recognized by its position on the backplane bus (`X119` = 1). If several charging points have that position, the first one counts.

**Identity comes from hardware.** Unique IDs are based on the MAC address and the UID of each charging controller. They survive a new IP address and a new start register.

**Do not trust zeros.** The controller returns 0 for registers that are not assigned. Using those values would create charging points that do not exist, and an energy meter that drops to 0 and back, which would add the full meter reading to the Energy dashboard again.

**The limit comes from the charger.** The slider for the charging current uses the maximum that the installer configured. The user can only lower it.

**Explain instead of hide.** The *Allow charging* switch stays visible in other release modes, because it still shows a useful state. Using it gives an error that explains which setting to change.

**The watchdog is restarted with two writes.** The controller ignores a value that is equal to the last one that was written. Nothing in the manual warns for this, and it was only found by testing on a real charger. See the [register map](REGISTERS.md#behavior-that-is-not-in-the-manual).

**No restart button.** Older firmware can be restarted over Modbus. Phoenix Contact removed that in firmware 1.9.1, because everyone on the network could do it (CVE-2026-44107).

**Restoring settings is optional and careful.** The controller does not tell that it restarted. The integration recognizes it by a lost connection, followed by a current that a user cannot have chosen on most chargers (0 A or 80 A). The current is written before the release, so charging never starts with the wrong current. It is off by default, because charging can start again without anybody asking for it, and because another system may do the same.

**A reversed meter is corrected by the user, not automatically.** Negative power could also be a vehicle that really delivers power. The correction is a switch for each charging point, because a charging park can have both. It is only applied in Home Assistant.

**Load management is part of the integration.** The load management of the controllers only divides power equally, and only within one server and its clients. It does not know other controllers, priorities or solar panels. An automation or blueprint cannot tell the difference between the current that the user wants and the one that fits at that moment, because the controller only has one register for it. The integration keeps the wishes itself. It goes down fast and up slowly, because the meter of the house and the one of the charger are never read at the same moment. Pausing takes longer, to spare the contactor and the vehicle. For solar power, it uses the median of the last 30 seconds.

**Load management is a config entry of its own.** It belongs to the building, not to one controller. Every controller reports its charging points every 5 seconds, then a plan is made for all of them, and that controller only writes its own. A charger that cannot be reached is not in the plan, but its power is still on the meter of the building, so it is never given away to others.

**Priority is strict, and ends when the vehicle leaves.** The vehicle that goes first gets everything it really uses, plus 2 A to find out if it can use more. The others are only paused if less than 6 A is left for them. It is bound to the visit of a vehicle, because most controllers do not know which vehicle it is.

**Pausing a charger with OCPP is done with a current of 0 A.** The charging release cannot be written in that mode. The manual says that a current below 6 A withdraws the release, and evcc [uses that](https://github.com/evcc-io/evcc/pull/23225) since 2025. It is known to work on real chargers, but has not been tested with this integration yet. [Veton advises against it](https://github.com/Veton-ev/Veton-EMS-Integration/blob/main/docs/ems-integration.md): a 0 that is left behind blocks the charger. That is why only a vehicle that is charging is paused, why an empty charger always offers at least 6 A, and why it can be turned off.

**First come, first served.** When there is not enough for the minimum of all vehicles, the ones that arrived first charge. The controllers disconnect the vehicle that charged the longest instead, which shares more fairly but switches more often.

**The watchdog is optional.** It changes how the charger behaves without Home Assistant, so the user has to choose it. It survives a shutdown on purpose: that is what it is for.

**Fixed polling interval of 5 seconds.** One update takes two short requests for a single charging point. That is fast enough for solar charging. Values that are constantly changing but rarely useful are disabled by default, to keep the database small.

**pymodbus with a version range.** Home Assistant ships with pymodbus for its own Modbus integration. A range avoids a conflict when that version changes. Versions 3.11.2, 3.13.1 and 3.16.3 were tested.

**Home Assistant 2026.10 or newer.** That is the oldest version the tests run on.

## Still to be verified on a real charger

Tested on a CHARX SEC-3000 with firmware 1.9.1, unless another version is mentioned, with one single-phase charging point and **no vehicle connected**. Most tests used the Modbus client of this integration, outside of Home Assistant.

- [x] Reading all registers
- [x] Changing the charging current, and withdrawing and giving the charging release
- [x] A restart of the controller, with firmware 1.9.5 and the integration running in Home Assistant
- [x] The watchdog timer: keeping it running, letting it expire, and starting it again

Also tested on two SEC-3000 controllers with firmware 1.6.3, three phases and a socket, in release mode OCPP. They are two servers, and one has a client behind it. See [the register map](REGISTERS.md#behavior-that-is-not-in-the-manual).

- [x] Reading all values while a vehicle charges on three phases
- [x] Changing the charging current from Home Assistant in release mode OCPP
- [x] What `X300` reads in release mode OCPP: 1 while a vehicle charges, 0 without a vehicle
- [x] A client controller behind a server: its charging point is found through the server
- [x] A client that was removed from the chain: the server no longer counts it, so no charging point is missing
- [x] A three-phase charger, a charger with a socket, and an installation with more than one charging point
- [x] Other firmware than 1.9.1: 1.6.3

This still has to be tested:

- [ ] All values during a single-phase charging session
- [ ] That a vehicle follows a new charging current, and stops and starts
- [ ] That the charging current drops to the fallback when the watchdog expires, and returns to the old value when Home Assistant is back
- [ ] The integration in a normal Home Assistant installation for a longer time
- [ ] Load management with real vehicles and a real electricity meter: the limit, the reserve, priority and solar charging
- [ ] Pausing in release mode OCPP: if charging stops and continues, what the backend and the invoice show, if it works after the driver ends the session, and if the watchdog ends a current of 0 A
- [ ] Load management together with the load management of the controllers
- [ ] A client controller that is lost while the integration runs, and comes back. Its charging point may then get another block, which the integration should follow by its UID.
- [ ] Whether the controller stores every new charging current in its flash memory. It remembers the value after a restart, and solar charging can change it often.
- [ ] Restoring settings that were really lost. A normal restart keeps them, so this can only be seen after something like a firmware update.
- [ ] A meter that is installed in reverse: the sign of the power and the current, and what the energy counter does
- [ ] Taking a charging point out of service, and unlocking a connector
- [ ] Firmware 1.7.x and 1.8.x

## Sources

- Phoenix Contact, *UM EN CHARX SEC*, 109999_en_c09 (firmware 1.9.1), the release notes up to firmware 1.9.5, the list of MQTT topics and the OpenAPI files of the REST interface. All of them are in the download area of the controller on the website of Phoenix Contact.
- The same manual, 109999_en_04 (firmware 1.5.1), [copy at TTI](https://www.tti.com/content/dam/tti-commons/supplier/phoenix-contact/doc/phoenix-contact-charx-control-modular-user-manual.pdf)
- Home Assistant, [Publish a custom integration](https://contributors.home-assistant.io/marketplace/guides/integrations/) and [quality scale](https://contributors.home-assistant.io/core/quality-scale/rules/)
- HACS, [publishing documentation](https://www.hacs.xyz/docs/publish/start/)
- Veton, [EMS integration guide](https://github.com/Veton-ev/Veton-EMS-Integration)
