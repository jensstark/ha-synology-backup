"""Coordinator for the Synology Backup integration."""

from __future__ import annotations

from datetime import datetime, timedelta
import logging

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import CONF_HOST
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers import issue_registry as ir
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import (
    API_BACKUP_TASK,
    BackupTask,
    SynologyApiError,
    SynologyAuthError,
    SynologyBackupApi,
    SynologyBackupData,
    SynologyConnectionError,
)
from .const import (
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SCHEDULED_TASKS,
    CONF_STALE_HOURS,
    DEFAULT_SCAN_INTERVAL_MINUTES,
    DEFAULT_SCHEDULED_TASKS,
    DEFAULT_STALE_HOURS,
    DOMAIN,
    ISSUE_AUTH_FAILED,
    REASON_FAILED,
    REASON_MISSING,
    REASON_NEVER,
    REASON_OFFLINE,
    REASON_STALE,
    RESULT_DONE,
    RESULT_NONE,
)

_LOGGER = logging.getLogger(__name__)

type SynologyBackupConfigEntry = ConfigEntry[SynologyBackupCoordinator]


class SynologyBackupCoordinator(DataUpdateCoordinator[SynologyBackupData]):
    """Polls one NAS: Hyper Backup tasks, snapshots and (optionally) scheduled tasks."""

    config_entry: SynologyBackupConfigEntry

    def __init__(
        self, hass: HomeAssistant, entry: SynologyBackupConfigEntry, api: SynologyBackupApi
    ) -> None:
        """Initialize the coordinator."""
        minutes = int(entry.options.get(CONF_SCAN_INTERVAL_MINUTES, DEFAULT_SCAN_INTERVAL_MINUTES))
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=f"{DOMAIN} {entry.data.get(CONF_HOST)}",
            update_interval=timedelta(minutes=minutes),
        )
        self.api = api
        self.stale_after = timedelta(
            hours=int(entry.options.get(CONF_STALE_HOURS, DEFAULT_STALE_HOURS))
        )
        self.scheduled_enabled = bool(
            entry.options.get(CONF_SCHEDULED_TASKS, DEFAULT_SCHEDULED_TASKS)
        )
        # Tasks seen at least once (also restored from the entity registry), so a
        # task that disappears from Hyper Backup is reported instead of silently dropped.
        self.known_task_ids: set[int] = set()
        self.task_names: dict[int, str] = {}
        # Device registry ID of the NAS; task devices point to it via via_device_id.
        self.nas_device_id: str | None = None

    @property
    def issue_id(self) -> str:
        """Repair issue ID for this entry."""
        return f"{ISSUE_AUTH_FAILED}_{self.config_entry.entry_id}"

    async def _async_update_data(self) -> SynologyBackupData:
        """Fetch everything from the NAS."""
        try:
            if not self.api.logged_in:
                await self.api.login()
            info = await self.api.get_info()
            tasks = await self.api.get_backup_tasks()
            snapshots = await self.api.get_snapshots()
            scheduled = await self.api.get_scheduled_tasks() if self.scheduled_enabled else {}
        except SynologyAuthError as err:
            ir.async_create_issue(
                self.hass,
                DOMAIN,
                self.issue_id,
                is_fixable=False,
                severity=ir.IssueSeverity.ERROR,
                translation_key=ISSUE_AUTH_FAILED,
                translation_placeholders={
                    "host": str(self.config_entry.data.get(CONF_HOST)),
                    "code": str(err.code),
                },
            )
            raise ConfigEntryAuthFailed(
                translation_domain=DOMAIN,
                translation_key="auth_failed",
                translation_placeholders={"code": str(err.code)},
            ) from err
        except SynologyApiError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="api_error",
                translation_placeholders={"api": f"{err.api}.{err.method}", "code": str(err.code)},
            ) from err
        except SynologyConnectionError as err:
            raise UpdateFailed(
                translation_domain=DOMAIN,
                translation_key="cannot_connect",
                translation_placeholders={"error": str(err)},
            ) from err
        ir.async_delete_issue(self.hass, DOMAIN, self.issue_id)
        for task in tasks.values():
            self.known_task_ids.add(task.task_id)
            self.task_names[task.task_id] = task.name
        return SynologyBackupData(
            info=info,
            hyper_backup=self.api.has_api(API_BACKUP_TASK),
            tasks=tasks,
            snapshots=snapshots,
            scheduled=scheduled,
        )

    def task(self, task_id: int) -> BackupTask | None:
        """Return the current data of a task, or None if it is missing."""
        return self.data.tasks.get(task_id)

    def problem_reasons(self, task_id: int, now: datetime | None = None) -> list[str]:
        """Why a task needs attention (empty list = all good)."""
        task = self.task(task_id)
        if task is None:
            return [REASON_MISSING]
        now = now or dt_util.utcnow()
        reasons: list[str] = []
        # While a job runs DSM may report an interim result; judge it when it is over.
        if not task.running and task.result not in (None, RESULT_DONE, RESULT_NONE):
            reasons.append(REASON_FAILED)
        if task.last_success is None:
            reasons.append(REASON_NEVER)
        elif now - task.last_success > self.stale_after:
            reasons.append(REASON_STALE)
        if task.target_online is False:
            reasons.append(REASON_OFFLINE)
        return reasons
