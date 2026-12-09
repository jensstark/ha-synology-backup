"""Constants for the Synology Backup integration."""

from __future__ import annotations

from typing import Final

from homeassistant.const import Platform

DOMAIN: Final = "synology_backup"
PLATFORMS: Final = [Platform.BINARY_SENSOR, Platform.SENSOR]

DEFAULT_PORT: Final = 5001
DEFAULT_VERIFY_SSL: Final = True

CONF_SCAN_INTERVAL_MINUTES: Final = "scan_interval_minutes"
CONF_STALE_HOURS: Final = "stale_hours"
CONF_SCHEDULED_TASKS: Final = "scheduled_tasks"

DEFAULT_SCAN_INTERVAL_MINUTES: Final = 15
DEFAULT_STALE_HOURS: Final = 26
DEFAULT_SCHEDULED_TASKS: Final = False
MIN_SCAN_INTERVAL_MINUTES: Final = 1
MAX_SCAN_INTERVAL_MINUTES: Final = 1440
MIN_STALE_HOURS: Final = 1
MAX_STALE_HOURS: Final = 2160

# Hyper Backup result values. Only "done" was seen on a real system; the others
# are taken from community sources. Anything else is reported as "other".
RESULT_DONE: Final = "done"
RESULT_NONE: Final = "none"
RESULT_OTHER: Final = "other"
RESULT_OPTIONS: Final = [
    RESULT_DONE,
    "failed",
    "partial",
    "cancel",
    "suspend",
    RESULT_NONE,
    RESULT_OTHER,
]

STATUS_WAITING: Final = "waiting"
STATUS_RUNNING: Final = "running"
STATUS_OPTIONS: Final = [STATUS_WAITING, STATUS_RUNNING]

# Problem reasons (attribute "reasons" of the problem binary sensor).
REASON_MISSING: Final = "task_missing"
REASON_FAILED: Final = "last_result_not_done"
REASON_STALE: Final = "no_recent_success"
REASON_NEVER: Final = "never_successful"
REASON_OFFLINE: Final = "target_offline"

ISSUE_AUTH_FAILED: Final = "auth_failed"
