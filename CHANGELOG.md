# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/).

## 0.1.3 - 2026-12-09

### Fixed
- `via_device_id` is passed to the `DeviceInfo` constructor instead of being
  set as an item afterwards; Home Assistant 2026.12 warned that item assignment
  stops working in 2027.12 (device infos are dataclasses now).

## 0.1.2 - 2026-12-09

### Changed
- User name and password are marked as `probatio.Secret` in the config and
  reauthentication forms, so validation errors never show their values.

### Fixed
- Corrected the 0.1.1 notes: probatio replaced voluptuous in Home Assistant
  **2026.9** (an `import voluptuous` is redirected to probatio there, so 0.1.0
  ran unchanged). The minimum stays 2026.10 for a different reason:
  `homeassistant.components.binary_sensor.const`, from which the integration
  imports `BinarySensorDeviceClass`, only exists from 2026.10 (not in
  2026.9.0–2026.9.4), and from 2026.10 the flow methods are typed with
  `probatio.Schema`.

## 0.1.1 - 2026-12-09

### Fixed
- Task devices link to the NAS device with `via_device_id` instead of the
  deprecated `via_device` (Home Assistant warned that it stops working in 2027.8).

### Changed
- Requires Home Assistant 2026.10 or newer. Form schemas use probatio
  (see the correction in 0.1.2).
- Tests run against Home Assistant 2026.10 on Python 3.14.

## 0.1.0 - 2026-12-09

### Added
- First release: read-only monitoring of Synology NAS backups via the DSM web API.
- One config entry per NAS (host, port, SSL verification, user, password), with
  reauthentication and a repair issue when the login is refused.
- Options: polling interval (default 15 minutes), threshold "no successful run
  for X hours" (default 26), optional task scheduler sensors.
- One device per Hyper Backup task with last run, last success, last result,
  next run, status, target size and a problem sensor (failed, stale, never
  successful, target offline or task missing).
- Snapshot count and newest snapshot for every shared folder that has snapshots.
- Diagnostics with credentials, host and serial number redacted.
