# Quality scale

The [Integration Quality Scale](https://contributors.home-assistant.io/core/quality-scale/rules/) has no official tiers for custom integrations, but its rules are a good guide. This is a self-assessment, not a rating by Home Assistant.

**Result:** the rules of all tiers are met or do not apply, except for the ones under [Open](#open).

## Open

| Rule | Tier | Remark |
| --- | --- | --- |
| dependency-transparency | Bronze | pymodbus meets this rule. The CHARX client itself is inside the integration, while Core would want it on PyPI. It is kept separate for that reason. |

## Does not apply

| Rule | Tier | Reason |
| --- | --- | --- |
| action-setup, docs-actions | Bronze | There are no custom actions |
| docs-conditions, docs-triggers | Bronze | There are no custom conditions or triggers |
| reauthentication-flow | Silver | Modbus has no login |
| inject-websession | Platinum | No HTTP is used |

## Met, with details

| Rule | Tier | How |
| --- | --- | --- |
| appropriate-polling | Bronze | 5 seconds, local, two requests per charging point at most |
| brands | Bronze | `brand/icon.png` and `brand/icon@2x.png` |
| config-flow-test-coverage | Bronze | 100%, including recovery from every error |
| unique-config-entry | Bronze | MAC address |
| action-exceptions | Silver | Errors are translated, and explain what to do |
| entity-unavailable, log-when-unavailable | Silver | Logged once at info level, on Home Assistant 2026.12 and newer. Older versions log it once as an error. |
| test-coverage | Silver | 98% in total |
| diagnostics | Gold | Without IP address, MAC addresses, serial numbers, RFID cards and vehicle IDs |
| discovery, discovery-update-info | Gold | DHCP. A Modbus request checks that the device is a CHARX before the user sees it. |
| dynamic-devices | Gold | New charging points appear within one update, and take part in the load management |
| repair-issues | Gold | Charging points that cannot be reached over Modbus |
| stale-devices | Gold | Charging points that are gone can be deleted by the user |
| strict-typing | Platinum | mypy in strict mode |
