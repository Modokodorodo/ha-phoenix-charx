# Opportunities

Ideas for later versions, with what they would bring and what stands in the way. Effort: S is a day or less, M is a few days, L is more.

## Do first

These make the first release trustworthy.

| Idea | Why | Effort |
| --- | --- | --- |
| Test control and the watchdog with a vehicle | The charger accepts everything, but it has not been tested that a vehicle follows. See the [checklist](RESEARCH.md#still-to-be-verified-on-a-real-charger). | S |
| Find testers with a SEC-3100, SEC-3150, three phases or several charging points | Most of the code for these cannot be tested on one charger | M |

## High value

| Idea | What it brings | What is needed | Effort |
| --- | --- | --- | --- |
| Switch between one and three phases for solar charging | Solar charging on three phases with less than 4.1 kW | Not possible over Modbus, and the charger needs a second contactor | L |
| Blueprint for dynamic prices | Charge during the cheapest hours before a departure time | Price integration of the user | M |
| Take turns | When there is not enough power for everyone, vehicles swap after some time instead of waiting until the first one leaves | A choice of how often, because every switch wears out the contactor | S |
| Priority by card or vehicle | Priority without an automation, for the cards that are in a list | RFID cards or vehicle IDs, which identify a person | S |
| Load management for more than one building | Chargers in different places in one Home Assistant | Choosing the chargers of each load management | S |
| Grid limit per phase | Protects a three-phase connection when one phase is used a lot | Power or current sensors for each phase, and the phase rotation | M |
| Use the quarter-hour average for the grid limit | Charges faster at the start of each quarter, because a capacity tariff uses the average | The average of the current quarter, which some meters send | M |
| Site limit for load management (register 167) | One limit for several charging points, divided by the charger itself | Register 167 can be written since firmware 1.7.3. Needs a test with a load circuit. | M |
| Detect a reversed energy meter | Tells the user when a vehicle is charging while the power is negative | Values of a charger that has this problem | S |
| RFID event | Start automations when a card is presented, and know who is charging | Register X275 only holds the last card, so the same card twice is not visible. Since firmware 1.9.0 the integration could clear it through X308. That would also clear it for other systems, so it has to be optional. | S |
| Session history | Energy, duration and card per session, with export for a company car | Storage, and a decision about privacy | M |

## More data

| Idea | What it brings | What is needed | Effort |
| --- | --- | --- | --- |
| MQTT as a second source | Changes appear right away instead of after 5 seconds. Adds the temperature, the time an RFID card was presented, the state of the load management, and more. | Port 8883 open, and a login. The topics are documented by Phoenix Contact. | L |
| ISO 15118 data for SEC-3050 and SEC-3150 | Requested energy, departure time and state of charge, if the vehicle shares them | MQTT, and a vehicle that supports it | L |
| Mobile network for SEC-3100 and SEC-3150 | Signal quality (registers 145 and 146) | A tester with a SIM card | S |
| Digital inputs and outputs (X295, X302) | Use free inputs and outputs of the charger in automations, such as a lamp or a key switch | Outputs can be in use by the charger, so disabled by default | M |
| Temperature derating (X104–X108) | Shows at which temperature the charger lowers the current | The temperature itself is only available through MQTT and REST | S |
| Connector lock (X303) | Lock and unlock a socket | Only works if locking is set to external control, which cannot be read | S |
| Phase rotation and imbalance | Better balancing with several charging points | REST interface | M |

## Control through REST

The REST interface may make it possible to change settings that Modbus can only read, such as the release mode or the allowlist. It could also show available firmware updates. Phoenix Contact publishes OpenAPI descriptions of the interface. Since firmware 1.9.1 every request needs a login, with a token that is valid for one hour, so the integration would also need a flow for changed passwords. It should stay optional, because Modbus covers normal use. Effort: L.

## Project

| Idea | What it brings | Effort |
| --- | --- | --- |
| Publish `charx/` as a library on PyPI | Other projects can use it, and Core would require it | S |
| Add the integration to the Marketplace catalog | Users can find it without adding the repository by hand | S, plus waiting for the review |
| German and French translations | Phoenix Contact is mostly used in Europe | S, with a native speaker |
| Work together with ha-charx3100 | One good integration is better for users than two. Its author has a SEC-3100. | S to start |
| Contact Phoenix Contact | Maybe permission to use the logo, and a fix for the differences between the manual and the controller | S |
| Contact brands that use CHARX | Veton and LadeFoxx use these controllers, according to evcc | S |

## Not planned

| Idea | Why not |
| --- | --- |
| Price logic inside the integration | Automations do this better, with any price source. They can change the charging mode. evcc is there for people who want a complete solution. |
| Own dashboard or card | The standard cards work well, and the maintenance cost is high |
| Cloud access | The charger works fully locally |
| SEC-1000 without a SEC-3xxx | It has no network connection |
| EV Charge Control series | Different hardware with different registers. Other integrations exist. |
