# Changelog

All notable changes to this project are documented here. The format follows
[Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the project uses
[semantic versioning](https://semver.org/).

## 0.1.1 - 2026-12-09

### Fixed
- Task devices link to the NAS device with `via_device_id` instead of the
  deprecated `via_device` (Home Assistant warned that it stops working in 2027.8).

### Changed
- Requires Home Assistant 2026.10 or newer: form schemas use probatio, which
  replaced voluptuous in Home Assistant 2026.10.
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
