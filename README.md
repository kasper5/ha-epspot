<img src="custom_components/epspot/brand/icon.png" width="72" alt="">

# EPspot for Home Assistant

Monitor EV charging, check which outlets are available and track spending across a single EPspot account. The integration starts in **read-only mode**. Starting and stopping sessions is optional.

This community project uses the EPspot web app's undocumented API. It may change without warning. Check that your provider permits automated access and keep the official app available.

[Changes](CHANGELOG.md) · [Report a problem](https://github.com/kasper5/ha-epspot/issues) · [Development and releases](CONTRIBUTING.md)

## Install

1. Download the source archive for a [release](https://github.com/kasper5/ha-epspot/releases) or clone this repository. Copy only `custom_components/epspot` into Home Assistant's `/config/custom_components/`.
2. Check that `/config/custom_components/epspot/manifest.json` exists. Restart Home Assistant.
3. Open **Settings → Devices & services → Add integration → EPspot (unofficial)**.

If your HACS installation can access the repository, add its GitHub URL as a custom repository of type **Integration** instead of copying files. Use one installation method. For upgrades, back up Home Assistant first. The included `install.sh` only upgrades version 0.2.1 to 0.4.0. Skip it for new installations and later versions.

## Connect your account

Use your EPspot login and the IDs for a single site. In your own EPspot session, the fields below can be found in a session record. Ask the operator if you do not know the site IDs. Never share a raw session record.

| Setup field | EPspot field | Purpose |
| --- | --- | --- |
| Provider ID | `providerRef` | Operator UUID |
| Plant ID | `plantRef` | Site UUID |
| Garage location ID | `locationRef` | Optional UUID for a single group of outlets |
| Favorite outlets | `outletId` | One unique label and ID per line |

Example with fictitious IDs

```text
P001=000-000-001
P002=000-000-002
```

| Mode | Outlets | Normal outlet refresh | Verification |
| --- | ---: | --- | --- |
| Garage location configured | 1–30 | Every minute in one request | All IDs must belong to that location |
| Individual outlets | 1–10 | Every five minutes | Setup checks the first outlet |

Use the full outlet name or the printed parking number, such as `P001`, when the name ends in “P 001”. In garage mode, run this read-only check in **Developer tools → Actions**. Confirm that every returned name matches its physical outlet.

```yaml
action: epspot.verify_outlets
data: {}
```

Open **Configure** on the integration to edit outlets, change the location or enable experimental controls.

## Read the sensors

- **Session** shows the account's status, outlet, open session count, power, energy, cost, duration and tariff. An active session can draw 0 kW when the car has reached its charge limit.
- **Outlets** show reported status and cable presence. An unavailable cable reading means the state is unknown. A busy outlet can belong to another account.
- **History** includes the last charge and account totals for the current month, previous month and current year. Costs are in SEK. Statistics cover all completed charging sessions returned for the account, including other sites.
- **Diagnostics** show API health, last successful garage and session reads, response time, consecutive errors and monitored outlet count.

Sessions normally refresh every minute and history every 15 minutes. A failed read delays further attempts. Check update times before relying on old values.

### How totals are calculated

Sessions are assigned to the month they **end** in Home Assistant's time zone. The ledger counts positive-energy sessions for averages and includes all reported fees in the total. Costs are rounded to the nearest öre per session. A corrected record replaces the previous entry with the same ID.

History can be incomplete before the first available record. The local ledger retains previously fetched sessions, even when the API returns fewer records later. **Removing the integration deletes its local history.** Back up before removing or reconfiguring the account.

## Optional charging controls

**Starting a session can cost money.** EPspot cannot identify your vehicle from a plugged-in cable. Check the physical outlet before each start. The integration never starts charging on its own.

| Action | Use |
| --- | --- |
| `epspot.check_connection` | Read-only check for a recent garage connection. Supply `event_time` in ISO 8601 format with a time zone. |
| `epspot.start_charging` | Requires a configured `outlet_id` and explicit `confirm: true`. The notification can also supply a `connection_id`. |
| `epspot.stop_charging` | Requires the same explicit confirmation and a single verified, stoppable session on your account at that outlet. |

User-initiated writes require an administrator. The integration serializes writes, checks current state and blocks rapid repeats for 60 seconds. It never automatically retries a paid start or stop. If a command times out, check the official app before trying again.

## Optional examples

The [Swedish charging notification](examples/epspot-laddningsnotis-v3.yaml) is a single automation. The [monthly report](examples/epspot_manadsrapport.yaml) is a Home Assistant package with a helper. Replace `example_car_*`, `notify.mobile_app_your_phone` and `/lovelace/charging` with your own entities and dashboard path before enabling either example.

The notification offers a start button for five minutes only when a single recent connection matches the vehicle event. A restart, ambiguous readings or an old connection can suppress the button. A cable swap between readings can go undetected. The monthly report checks for fresh history on the first day of the month from 08:00 local time.

## Troubleshooting

| Symptom | First check |
| --- | --- |
| Authentication failed | Reauthenticate the existing entry with the current password to preserve history. |
| Missing outlet or name mismatch | Check the location UUID, label and printed ID. Avoid inferring IDs from nearby outlets. |
| Old totals or degraded API | Check diagnostic timestamps and wait for the next successful read. |
| No start button | Check vehicle sensors, garage mode and recent connection history. Use the official app if uncertain. |

Protect Home Assistant storage and backups. Redact email addresses, tokens, billing details, locations and device identifiers before reporting an issue.
