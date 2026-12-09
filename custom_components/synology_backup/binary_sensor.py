"""Problem sensors of the Synology Backup integration."""

from __future__ import annotations

from collections.abc import Mapping
from typing import Any

from homeassistant.components.binary_sensor import (
    BinarySensorEntity,
    BinarySensorEntityDescription,
)
from homeassistant.components.binary_sensor.const import BinarySensorDeviceClass
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import SynologyBackupConfigEntry
from .entity import TaskEntity

PARALLEL_UPDATES = 0

PROBLEM = BinarySensorEntityDescription(
    key="problem",
    translation_key="problem",
    device_class=BinarySensorDeviceClass.PROBLEM,
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: SynologyBackupConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up one problem sensor per Hyper Backup task (also for missing tasks)."""
    coordinator = entry.runtime_data
    added: set[int] = set()

    @callback
    def _add_new() -> None:
        new_ids = sorted((coordinator.known_task_ids | set(coordinator.data.tasks)) - added)
        added.update(new_ids)
        if new_ids:
            async_add_entities(ProblemSensor(coordinator, PROBLEM, i) for i in new_ids)

    _add_new()
    entry.async_on_unload(coordinator.async_add_listener(_add_new))


class ProblemSensor(TaskEntity, BinarySensorEntity):
    """On if the last run failed, no success within the threshold, target offline or task gone."""

    @property
    def available(self) -> bool:
        """Stay available for a missing task: that is exactly the problem to report."""
        return self.coordinator.last_update_success

    @property
    def is_on(self) -> bool:
        """Return whether the task needs attention."""
        return bool(self.coordinator.problem_reasons(self.task_id))

    @property
    def extra_state_attributes(self) -> Mapping[str, Any]:
        """Return the reasons and the threshold."""
        task = self.task
        return {
            "reasons": self.coordinator.problem_reasons(self.task_id),
            "stale_after_hours": int(self.coordinator.stale_after.total_seconds() // 3600),
            "last_success": task.last_success.isoformat() if task and task.last_success else None,
        }
