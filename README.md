# Synology Backup for Home Assistant

[Deutsch](README.de.md)

Read-only monitoring of **Hyper Backup** tasks and **snapshots** on Synology NAS
(DSM 7) in Home Assistant. Built for the question "Did last night's backup
work?": one problem sensor per backup task that turns on when the last run
failed, when there was no successful run for too long, when the target is
offline or when the task disappeared.

The integration never starts, stops or changes anything on the NAS. It only
calls `list`, `status`, `get` and `getinfo` methods of the DSM web API.

## Requirements

- Home Assistant 2026.10 or newer (the integration imports `BinarySensorDeviceClass` from
  `homeassistant.components.binary_sensor.const`, which 2026.9 does not have yet)
- Synology NAS with DSM 7 (tested with DSM 7.4.1 on a DS923+ and a DS124)
- A **DSM user of its own** for this integration (not the one of the Synology
  DSM integration), with two-factor authentication off.
  The Hyper Backup API is only answered for members of the
  **administrators** group. Restrict the user as far as DSM allows:
  - Control Panel → Application Privileges: deny everything except **DSM**;
    restrict DSM to the IP address of Home Assistant.
  - Shared folders: no access.
  - A long password that is used nowhere else.

## Installation

### Marketplace (HACS)

1. **Settings → Marketplace → ⋮ → Add from link**:
   `https://github.com/jensstark/ha-synology-backup`, type **Integration**.
2. Install *Synology Backup* and restart Home Assistant.

### Manual

Copy `custom_components/synology_backup` to `/config/custom_components/` and
restart Home Assistant.

## Configuration

**Settings → Devices & services → Add integration → Synology Backup**, once per NAS:

| Field | Meaning |
|---|---|
| Host | Name or IP address of the NAS |
| Port | HTTPS port of DSM, default 5001 |
| Verify SSL certificate | On by default; needs a certificate that matches the host name |
| Username / Password | The dedicated DSM user |

The serial number of the NAS identifies the entry, so the same NAS cannot be
added twice.

### Options

| Option | Default | Meaning |
|---|---|---|
| Polling interval | 15 min | How often the NAS is asked |
| Problem if no successful backup for | 26 h | Threshold of the problem sensor |
| Sensors for task scheduler entries | off | Next run of user-defined scheduled tasks |

## Entities

### Per Hyper Backup task (one device per task)

| Entity | Type | Content |
|---|---|---|
| Last run | timestamp | End of the last run |
| Last success | timestamp | End of the last successful run |
| Last result | enum | `done`, `failed`, `partial`, `cancel`, `suspend`, `none`, `other`; attribute `raw_result` |
| Next run | timestamp | Next scheduled run |
| Status | enum | `waiting` / `running`; attributes `raw_status`, `progress` |
| Target size | data size | Space the backup uses on the target |
| Problem | binary (problem) | On if one of the reasons below applies; attribute `reasons` |

Problem reasons: `last_result_not_done`, `no_recent_success`,
`never_successful`, `target_offline`, `task_missing`.

A task that disappears from Hyper Backup keeps its device; its sensors become
unavailable and the problem sensor turns on (`task_missing`). Remove the device
in the UI once that is intended.

### Per NAS

- **Snapshots *share*** and **Newest snapshot *share*** for every shared folder
  that has at least one snapshot.
- With the option on: **Next run *task*** for every user-defined task of the
  task scheduler. DSM's API offers no last run or result for these tasks.

## Example automation

```yaml
triggers:
  - trigger: state
    entity_id: binary_sensor.backup_nas_problem
    to: "on"
actions:
  - action: notify.notify
    data:
      message: >
        Backup problem: {{ state_attr('binary_sensor.backup_nas_problem', 'reasons') | join(', ') }}
```

## Known limitations

- Result values other than `done` and running states have not been observed on
  a real system yet; unknown values are shown as `other` with the raw value
  as attribute.
- The target size is reported in KiB by DSM.
- No last run or result for task scheduler entries (not offered by the API).
- Hyper Backup Vault (the receiving side) is not monitored.

## Troubleshooting

- **Invalid authentication although the password is right:** the user may not
  be allowed to use DSM (application privileges) or the account uses 2FA.
- **IP blocked:** DSM blocks an address after repeated failed logins
  (Control Panel → Security → Protection → Allow/Block list).
- **Diagnostics:** integration → ⋮ → Download diagnostics. Credentials, host
  and serial number are redacted.

## Removal

Settings → Devices & services → Synology Backup → ⋮ → Delete, then remove the
integration in the Marketplace (or delete the folder) and delete the DSM user.

## License

MIT
