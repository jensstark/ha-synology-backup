"""Sensors of the Synology Backup integration."""

from __future__ import annotations

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import datetime
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import EntityCategory, UnitOfInformation
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .api import BackupTask, ScheduledTask, ShareSnapshots
from .const import (
    RESULT_OPTIONS,
    RESULT_OTHER,
    STATUS_OPTIONS,
    STATUS_RUNNING,
    STATUS_WAITING,
)
from .coordinator import SynologyBackupConfigEntry, SynologyBackupCoordinator
from .entity import NasEntity, TaskEntity

PARALLEL_UPDATES = 0

type StateType = datetime | str | int | None


def _result(task: BackupTask) -> str | None:
    if task.result is None:
        return None
    return task.result if task.result in RESULT_OPTIONS else RESULT_OTHER


def _status(task: BackupTask) -> str:
    return STATUS_RUNNING if task.running else STATUS_WAITING


@dataclass(frozen=True, kw_only=True)
class TaskSensorDescription(SensorEntityDescription):
    """Describes a sensor of a Hyper Backup task."""

    value_fn: Callable[[BackupTask], StateType]
    attrs_fn: Callable[[BackupTask], Mapping[str, Any]] | None = None


TASK_SENSORS: tuple[TaskSensorDescription, ...] = (
    TaskSensorDescription(
        key="last_run",
        translation_key="last_run",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda t: t.last_run,
    ),
    TaskSensorDescription(
        key="last_success",
        translation_key="last_success",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda t: t.last_success,
    ),
    TaskSensorDescription(
        key="last_result",
        translation_key="last_result",
        device_class=SensorDeviceClass.ENUM,
        options=RESULT_OPTIONS,
        value_fn=_result,
        attrs_fn=lambda t: {"raw_result": t.result, "error_code": t.error_code},
    ),
    TaskSensorDescription(
        key="next_run",
        translation_key="next_run",
        device_class=SensorDeviceClass.TIMESTAMP,
        value_fn=lambda t: t.next_run,
        attrs_fn=lambda t: {"schedule_enabled": t.schedule_enabled},
    ),
    TaskSensorDescription(
        key="status",
        translation_key="status",
        device_class=SensorDeviceClass.ENUM,
        options=STATUS_OPTIONS,
        value_fn=_status,
        attrs_fn=lambda t: {
            "raw_status": t.status,
            "state": t.state,
            "progress": t.progress if t.running else None,
        },
    ),
    TaskSensorDescription(
        key="target_size",
        translation_key="target_size",
        device_class=SensorDeviceClass.DATA_SIZE,
        state_class=SensorStateClass.MEASUREMENT,
        native_unit_of_measurement=UnitOfInformation.KIBIBYTES,
        suggested_unit_of_measurement=UnitOfInformation.GIBIBYTES,
        suggested_display_precision=1,
        value_fn=lambda t: t.target_used_kib,
        attrs_fn=lambda t: {
            "target_online": t.target_online,
            "source_size_kib": t.target_source_kib,
            "encrypted": t.encrypted,
        },
    ),
)

SNAPSHOT_COUNT = SensorEntityDescription(
    key="snapshot_count",
    translation_key="snapshot_count",
    state_class=SensorStateClass.MEASUREMENT,
)
SNAPSHOT_NEWEST = SensorEntityDescription(
    key="snapshot_newest",
    translation_key="snapshot_newest",
    device_class=SensorDeviceClass.TIMESTAMP,
)
SCHEDULED_NEXT = SensorEntityDescription(
    key="scheduled_next_run",
    translation_key="scheduled_next_run",
    device_class=SensorDeviceClass.TIMESTAMP,
    entity_category=EntityCategory.DIAGNOSTIC,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SynologyBackupConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up the sensors; tasks and shares that appear later are added on the fly."""
    coordinator = entry.runtime_data
    tasks_added: set[int] = set()
    shares_added: set[str] = set()
    scheduled_added: set[int] = set()

    @callback
    def _add_new() -> None:
        data = coordinator.data
        new: list[SensorEntity] = []
        for task_id in sorted((coordinator.known_task_ids | set(data.tasks)) - tasks_added):
            tasks_added.add(task_id)
            new.extend(TaskSensor(coordinator, d, task_id) for d in TASK_SENSORS)
        for share, snaps in sorted(data.snapshots.items()):
            if share in shares_added or snaps.count == 0:
                continue
            shares_added.add(share)
            new.append(SnapshotCountSensor(coordinator, share))
            new.append(SnapshotNewestSensor(coordinator, share))
        for task_id, sched in sorted(data.scheduled.items()):
            if task_id in scheduled_added or not _is_user_task(sched):
                continue
            scheduled_added.add(task_id)
            new.append(ScheduledTaskSensor(coordinator, task_id, sched.name))
        if new:
            async_add_entities(new)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


def _is_user_task(task: ScheduledTask) -> bool:
    """Scheduler entries of Hyper Backup duplicate the task devices; skip them."""
    return task.app_name is None


class TaskSensor(TaskEntity, SensorEntity):
    """A sensor of one Hyper Backup task."""

    entity_description: TaskSensorDescription

    @property
    def native_value(self) -> StateType:
        """Return the state."""
        task = self.task
        return None if task is None else self.entity_description.value_fn(task)

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return extra attributes."""
        task = self.task
        if task is None or self.entity_description.attrs_fn is None:
            return None
        return self.entity_description.attrs_fn(task)


class _ShareSensor(NasEntity, SensorEntity):
    """Base for the snapshot sensors of one shared folder."""

    def __init__(
        self,
        coordinator: SynologyBackupCoordinator,
        description: SensorEntityDescription,
        share: str,
    ) -> None:
        super().__init__(coordinator, description, share)
        self.share = share
        self._attr_translation_placeholders = {"share": share}

    @property
    def snapshots(self) -> ShareSnapshots | None:
        """Current snapshot data of the share."""
        return self.coordinator.data.snapshots.get(self.share)

    @property
    def available(self) -> bool:
        """Unavailable if the share is gone."""
        return super().available and self.snapshots is not None


class SnapshotCountSensor(_ShareSensor):
    """Number of snapshots of a shared folder."""

    def __init__(self, coordinator: SynologyBackupCoordinator, share: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, SNAPSHOT_COUNT, share)

    @property
    def native_value(self) -> int | None:
        """Return the number of snapshots."""
        snaps = self.snapshots
        return None if snaps is None else snaps.count


class SnapshotNewestSensor(_ShareSensor):
    """Time of the newest snapshot of a shared folder."""

    def __init__(self, coordinator: SynologyBackupCoordinator, share: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, SNAPSHOT_NEWEST, share)

    @property
    def native_value(self) -> datetime | None:
        """Return the newest snapshot time."""
        snaps = self.snapshots
        return None if snaps is None else snaps.newest


class ScheduledTaskSensor(NasEntity, SensorEntity):
    """Next run of a task scheduler entry (DSM offers no last run or result)."""

    def __init__(self, coordinator: SynologyBackupCoordinator, task_id: int, name: str) -> None:
        """Initialize the sensor."""
        super().__init__(coordinator, SCHEDULED_NEXT, str(task_id))
        self.task_id = task_id
        self._attr_translation_placeholders = {"name": name}

    @property
    def scheduled(self) -> ScheduledTask | None:
        """Current data of the scheduled task."""
        return self.coordinator.data.scheduled.get(self.task_id)

    @property
    def available(self) -> bool:
        """Unavailable if the task is gone or the option was switched off."""
        return super().available and self.scheduled is not None

    @property
    def native_value(self) -> datetime | None:
        """Return the next run."""
        sched = self.scheduled
        return None if sched is None else sched.next_run

    @property
    def extra_state_attributes(self) -> Mapping[str, Any] | None:
        """Return whether the task is enabled and its type."""
        sched = self.scheduled
        if sched is None:
            return None
        return {"enabled": sched.enabled, "task_type": sched.task_type}
