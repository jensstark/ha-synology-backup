"""The Synology Backup integration: read-only Hyper Backup and snapshot monitoring."""

from __future__ import annotations

from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import (
    config_validation as cv,
    device_registry as dr,
    issue_registry as ir,
)
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.util import dt as dt_util

from .api import SynologyBackupApi
from .const import DEFAULT_PORT, DEFAULT_VERIFY_SSL, DOMAIN, PLATFORMS
from .coordinator import SynologyBackupConfigEntry, SynologyBackupCoordinator
from .entity import MANUFACTURER, nas_id, task_device_id

CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)


async def async_setup_entry(hass: HomeAssistant, entry: SynologyBackupConfigEntry) -> bool:
    """Log in, fetch the first data and set up the platforms."""
    verify_ssl = bool(entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL))
    api = SynologyBackupApi(
        async_get_clientsession(hass, verify_ssl=verify_ssl),
        entry.data[CONF_HOST],
        int(entry.data.get(CONF_PORT, DEFAULT_PORT)),
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
        tz=dt_util.get_default_time_zone(),
    )
    coordinator = SynologyBackupCoordinator(hass, entry, api)
    _restore_known_tasks(hass, entry, coordinator)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    info = coordinator.data.info
    nas_device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, nas_id(entry))},
        name=entry.title,
        manufacturer=MANUFACTURER,
        model=info.model,
        sw_version=info.version,
    )
    coordinator.nas_device_id = nas_device.id
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_update_listener))
    return True


def _restore_known_tasks(
    hass: HomeAssistant, entry: SynologyBackupConfigEntry, coordinator: SynologyBackupCoordinator
) -> None:
    """Remember tasks that already have a device, so a missing task is reported."""
    prefix = task_device_id(entry, 0)[:-1]
    registry = dr.async_get(hass)
    for device in dr.async_entries_for_config_entry(registry, entry.entry_id):
        for domain, identifier in device.identifiers:
            suffix = identifier.removeprefix(prefix)
            if domain == DOMAIN and suffix != identifier and suffix.isdigit():
                coordinator.known_task_ids.add(int(suffix))
                if device.name:
                    coordinator.task_names[int(suffix)] = device.name


async def _async_update_listener(hass: HomeAssistant, entry: SynologyBackupConfigEntry) -> None:
    """Reload when the options change."""
    await hass.config_entries.async_reload(entry.entry_id)


async def async_unload_entry(hass: HomeAssistant, entry: SynologyBackupConfigEntry) -> bool:
    """Unload the platforms and end the DSM session."""
    unloaded = await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
    if unloaded:
        await entry.runtime_data.api.logout()
        ir.async_delete_issue(hass, DOMAIN, entry.runtime_data.issue_id)
    return unloaded


async def async_remove_config_entry_device(
    hass: HomeAssistant, entry: SynologyBackupConfigEntry, device: dr.DeviceEntry
) -> bool:
    """Allow removing the device of a task that no longer exists in Hyper Backup."""
    coordinator = entry.runtime_data
    for task_id in list(coordinator.known_task_ids):
        if (DOMAIN, task_device_id(entry, task_id)) in device.identifiers:
            if coordinator.task(task_id) is not None:
                return False
            coordinator.known_task_ids.discard(task_id)
            return True
    return False
