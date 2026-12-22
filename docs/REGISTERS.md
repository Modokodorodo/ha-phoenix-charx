# Register map

Modbus registers of the CHARX SEC-3xxx controllers that this integration uses, or could use.

**Source:** Phoenix Contact user manual *UM EN CHARX SEC*, document 109999_en_c09 (2026-10-23, firmware 1.9.1), and the release notes up to firmware 1.9.5. The registers that this integration uses are the same in the manual for firmware 1.5.1 (109999_en_04). The column *Checked* says what was confirmed by reading a real CHARX SEC-3000 with firmware 1.9.1.

## Basics

- Modbus/TCP on port 502, server address 1
- Holding registers (function 3) and input registers (function 4) return the same values
- Values of 32 and 64 bits start with the most significant word
- Text is ASCII, two characters per register, padded with zeros
- Registers 0–999 describe the installation. Charging point *n* uses `n × 1000` to `n × 1000 + 999`, written as `Xnnn` below.
- Start registers are automatic (-1) by default. If one is set by hand, charging points that are still automatic cannot be reached.

## Behavior that is not in the manual

Seen on a real SEC-3000 with firmware 1.9.1:

- **Registers that are not assigned read as 0.** There is no Modbus error, not even for a charging point that does not exist. That is why this integration recognizes a charging point by its UID (`X113`), and only trusts a reading when the vehicle status (`X299`) is not empty.
- The device designation is an internal name: a SEC-3000 reports `ev3000`.
- A block of 76 registers (`X232`–`X307`) can be read with one request, in about 15 to 95 ms.
- The energy of the last session (`X289`) stays after the vehicle leaves.
- On a single-phase charger, voltage and current of L2 and L3 are 0.
- `X301` can be written in every release mode. According to Veton, some firmware sets a value that was written to 0 again shortly after. With load management on, this integration then writes it again.
- A new maximum current (`X301`) or charging release (`X300`) can be read back within 0.2 seconds.
- **The watchdog timer (`X307`) counts down, and reads as 0 after it expires.** `X301` does not change when that happens.
- **Writing the same value to `X307` twice does nothing.** The controller compares it with the last value that was written, not with the time that is left, so the watchdog expires even though it is written regularly. This is also the case after it has expired. This integration writes two different values each time, which always restarts it.

- **The registers are filled step by step while the controller starts.** Seen with firmware 1.9.5, about three minutes after a restart from the web interface: first everything reads 0, including the number of charging points. About 25 seconds later, the UID and vehicle status appear, and 1 to 2 seconds after that the release mode, `X300`, `X304`, and finally `X301`, `X306` and `X307`. This integration waits for the last ones.
- `X300`, `X301`, `X306` and `X307` keep their values during such a restart.
- After an update to firmware 1.9.5, `X300` was 0 and `X301` was 80. Before the update they were 1 and 16. `X306` and `X307` still had their old values.
- **Energy values (`X250`, `X254`, `X258`) use 4 registers.** The manual lists them as 2, but the next value only starts 4 registers later, and on a real charger the meter reading was in the last of the 4.

Seen on two SEC-3000 servers with firmware 1.6.3, release mode OCPP, three phases and a socket. One server has a client SEC-3000 behind it. The client in between was removed from the chain.

- **Reading is slower than on 1.9.1.** The status block (`X232`–`X307`) takes about 400 ms, up to about 0.85 s, and the configuration block about 100 ms. The installation block (100–167) takes about 8 ms. A charging point of a client is not slower than the one of the server itself.
- The charging points of a client are numbered after the one of the server, and also report position 1 in `X119`. `X116` differs for each controller.
- **A client that was removed from the chain is not counted in register 114.** It only counts the charging points that are there, and the remaining client uses block 2.
- In release mode OCPP, `X300` reads 1 while a vehicle charges (`C2`), and 0 when no vehicle is connected (`A1`).
- With a vehicle charging on three phases at a maximum of 16 A, `X297` reads 16 and the current is about 15.3 A on each phase.
- `X298` keeps the capacity of the last cable after it is unplugged.
- The names of the charging points are not in any register. The REST interface tells them without a login: `GET /api/v1.0/charging-points` returns `charging_points`, with a `charging_controller_device_uid` that is the same as `X113`, and a `charging_point_name`. A server also lists its clients, and charging points that were removed from the chain.

## Differences between firmware versions

| Firmware | Change |
| --- | --- |
| 1.4.2 | Start registers can be set by hand |
| 1.7.3 | Register 167 can be written. Fixes wrong values in `X299`. |
| 1.9.0 | New register `X308`: setting the clear bit empties the last RFID card (`X275`). It is in the release notes, but not in the register table of the manual. |
| 1.9.1 | Registers 165 and 166, which restarted the controllers, are gone. This was security problem CVE-2026-44107. |

## Installation (0–999)

| Register | Words | Access | Meaning | Used | Checked |
| --- | --- | --- | --- | --- | --- |
| 100 | 10 | R | Device designation | Yes | Yes |
| 110 | 4 | R | Software version | Yes | Yes |
| 114 | 1 | R | Number of charging controllers | Yes | Yes |
| 115, 118 | 3 each | R | MAC address of ETH0 and ETH1 | Yes | Yes |
| 121–144 | 4 each | R | IP address, subnet mask and gateway | No | |
| 145 | 1 | R | Modem status (0–4) | No | |
| 146 | 1 | R | Modem signal quality (0–5) | No | |
| 147, 148 | 1 each | R | Controllers with a non-critical error, and in status E or F | No | |
| 149 | 1 | R | Free charging points | No | |
| 150, 151 | 1 each | R | Occupied charging points, and charging points in use | Yes | |
| 152 | 2 | R | Total active power, mW | Yes | |
| 154, 156 | 2 each | R | Total reactive power (mvar) and apparent power (mVA) | No | |
| 158, 160, 162 | 2 each | R | Total current per phase, mA. -1 if the phase rotation is unknown. | No | |
| 164 | 1 | R/(W) | Availability of all charging controllers. Only writable if configured. | No | |
| 165, 166 | 1 each | W | Restart the head controller, or all controllers. Removed in firmware 1.9.1. | No | |
| 167 | 1 | R/W | Dynamic maximum current for load management, A. 65535 if not used. | No | Reads 65535 |

## Charging point: settings

| Register | Words | Access | Meaning | Used | Checked |
| --- | --- | --- | --- | --- | --- |
| X100 | 1 | R | 0: socket, 1: attached cable | Yes | Yes |
| X101, X102 | 1 each | R | Configured maximum and minimum current, A | Yes | Yes |
| X103 | 1 | R | Residual current sensor configured | No | |
| X104–X108 | 1 each | R | Temperature derating | No | |
| X109–X111 | 1 each | R | Ventilation, proximity and overcurrent settings | No | |
| X112 | 1 | R | Type of energy meter, 0: none, 65535: unknown | Yes | Yes |
| X113 | 3 | R | UID of the charging controller | Yes | Yes |
| X116 | 3 | R | UID of the client or server controller it belongs to. On a SEC-3000 this is not the same as `X113`. | No | Yes |
| X119 | 1 | R | Position on the backplane bus. The SEC-3xxx itself is 1. | Yes | Yes |
| X120 | 1 | R | Release mode: 0 dashboard, 1 local allowlist, 2 external, 3 permanent, 4 OCPP, 5 Modbus | Yes | Yes |

## Charging point: live values

| Register | Words | Access | Meaning | Used | Checked |
| --- | --- | --- | --- | --- | --- |
| X232, X234, X236 | 2 each | R | Voltage L1–L3, mV | Yes | L1 |
| X238, X240, X242 | 2 each | R | Current L1–L3, mA | Yes | |
| X244 | 2 | R | Active power, mW | Yes | |
| X246 | 2 | R | Reactive power, mvar, signed | Yes | |
| X248 | 2 | R | Apparent power, mVA | Yes | |
| X250 | 4 | R | Active energy, Wh | Yes | Yes |
| X254, X258 | 4 each | R | Reactive energy (varh) and apparent energy (VAh) | No | |
| X262, X264 | 2, 1 | R | State of charge. Placeholder, returns 0. | No | Reads 0 |
| X265 | 10 | R | Last vehicle ID (EVCC ID) | Yes | |
| X275 | 10 | R | Last RFID card | Yes | |
| X285 | 2 | R | Connected time, s | Yes | |
| X287 | 2 | R | Charging time, s | Yes | |
| X289 | 4 | R | Energy of the session, Wh | Yes | Yes |
| X293 | 2 | R | Error bits, see below | Yes | |
| X295 | 1 | R | Digital inputs, 1 bit each | No | |
| X296 | 1 | R | PWM duty cycle, % | Yes | Yes |
| X297 | 1 | R | Current offered to the vehicle, A | Yes | |
| X298 | 1 | R | Capacity of the cable, A | Yes | |
| X299 | 1 | R | Vehicle status: A1, A2, B1, B2, C1, C2, E0, F0 or IN | Yes | A1 |

## Charging point: control

| Register | Access | Meaning | Used |
| --- | --- | --- | --- |
| X300 | R/(W) | Charging release. Only writable in release mode Modbus. | Yes |
| X301 | R/W | Maximum charging current, 6–80 A. **Any other value withdraws the charging release.** | Yes |
| X302 | R/W | Digital outputs, 4 bits each | No |
| X303 | R/(W) | Connector lock. Only writable if set to external control. | No |
| X304 | R/(W) | 0: out of service (status F). Only writable in release mode Modbus. | Yes |
| X305 | R/W | 1 unlocks the connector, unless the lock is set to external control | Yes |
| X306 | R/W | Maximum current after the watchdog expires, 6–80 A | Yes |
| X307 | R/W | Watchdog timer in seconds. Writing a *different* value starts it again, 65535 switches it off. | Yes |
| X308 | R/W | Clears the last RFID card. Firmware 1.9.0 and newer. | No |

Writing uses function 16 with one register per request, like evcc does. The authors of [ha-charx3100](https://github.com/wilcostienezen/ha-charx3100) report that the controller answers function 6 with the previous value.

## Error bits

Error *n* in the manual is bit *n - 1*. The manual gives an example that confirms this: `0x0000 0040` is error 7, *RFID reader error*.

| Error | Meaning | | Error | Meaning |
| --- | --- | --- | --- | --- |
| 1 | Temperature too high | | 24 | Lock state unknown |
| 2 | Temperature derating active | | 25 | Overcurrent detected |
| 4 | Configuration error | | 26 | No communication with the energy meter |
| 5 | Paused by load management | | 27 | Vehicle needs ventilation, rejected |
| 6 | Event actions unclear | | 28 | Contactor error |
| 7 | RFID reader error | | 29 | Vehicle diode error |
| 17 | 13 A and 20 A cable rejected | | 30 | Power supply error |
| 18 | 13 A cable rejected | | 31 | Residual current detected |
| 19 | Proximity pilot (PP) error | | 32 | Residual current sensor self-test failed |
| 20 | Control pilot (CP) error | | | |
| 21 | Vehicle error | | | |
| 22 | Locking error | | | |
| 23 | Unlocking error | | | |

Errors 2 and 5 are normal behavior of the charger. They are shown by the *Error* sensor, but do not turn on the *Problem* sensor.
