"""Base entities for the Synology Backup integration."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity import EntityDescription
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import BackupTask
from .const import DOMAIN
from .coordinator import SynologyBackupConfigEntry, SynologyBackupCoordinator

MANUFACTURER = "Synology"


def nas_id(entry: SynologyBackupConfigEntry) -> str:
    """Stable ID of the NAS (serial number, the entry's unique ID)."""
    return entry.unique_id or entry.entry_id


def task_device_id(entry: SynologyBackupConfigEntry, task_id: int) -> str:
    """Device identifier of a Hyper Backup task."""
    return f"{nas_id(entry)}_task_{task_id}"


class NasEntity(CoordinatorEntity[SynologyBackupCoordinator]):
    """An entity of the NAS device (snapshots, scheduled tasks)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SynologyBackupCoordinator,
        description: EntityDescription,
        key_suffix: str,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        entry = coordinator.config_entry
        self._attr_unique_id = f"{nas_id(entry)}_{description.key}_{key_suffix}"
        info = coordinator.data.info
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, nas_id(entry))},
            name=entry.title,
            manufacturer=MANUFACTURER,
            model=info.model,
            sw_version=info.version,
        )


class TaskEntity(CoordinatorEntity[SynologyBackupCoordinator]):
    """An entity of one Hyper Backup task (one device per task)."""

    _attr_has_entity_name = True

    def __init__(
        self,
        coordinator: SynologyBackupCoordinator,
        description: EntityDescription,
        task_id: int,
    ) -> None:
        """Initialize the entity."""
        super().__init__(coordinator)
        self.entity_description = description
        self.task_id = task_id
        entry = coordinator.config_entry
        self._attr_unique_id = f"{task_device_id(entry, task_id)}_{description.key}"
        identifiers = {(DOMAIN, task_device_id(entry, task_id))}
        name = coordinator.task_names.get(task_id, f"Hyper Backup {task_id}")
        # Pass via_device_id to the constructor: item assignment is deprecated
        # since DeviceInfo became a dataclass (Home Assistant 2026.12).
        if coordinator.nas_device_id is not None:
            self._attr_device_info = DeviceInfo(
                identifiers=identifiers,
                name=name,
                manufacturer=MANUFACTURER,
                model="Hyper Backup",
                via_device_id=coordinator.nas_device_id,
            )
        else:
            self._attr_device_info = DeviceInfo(
                identifiers=identifiers, name=name, manufacturer=MANUFACTURER, model="Hyper Backup"
            )

    @property
    def task(self) -> BackupTask | None:
        """Current task data."""
        return self.coordinator.task(self.task_id)

    @property
    def available(self) -> bool:
        """Unavailable while the task is missing (the problem sensor reports that)."""
        return super().available and self.task is not None
