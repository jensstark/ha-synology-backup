"""Diagnostics for the Synology Backup integration."""

from __future__ import annotations

from dataclasses import asdict
from typing import Any

from homeassistant.components.diagnostics import async_redact_data
from homeassistant.const import CONF_HOST, CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant

from .coordinator import SynologyBackupConfigEntry

TO_REDACT = {CONF_PASSWORD, CONF_USERNAME, CONF_HOST, "serial", "unique_id"}


async def async_get_config_entry_diagnostics(
    hass: HomeAssistant, entry: SynologyBackupConfigEntry
) -> dict[str, Any]:
    """Return entry settings (credentials redacted) and the parsed data, no raw DSM answers."""
    coordinator = entry.runtime_data
    data = coordinator.data
    return {
        "entry": async_redact_data(
            {
                "data": dict(entry.data),
                "options": dict(entry.options),
                "unique_id": entry.unique_id,
            },
            TO_REDACT,
        ),
        "last_update_success": coordinator.last_update_success,
        "last_exception": repr(coordinator.last_exception) if coordinator.last_exception else None,
        "known_task_ids": sorted(coordinator.known_task_ids),
        "data": async_redact_data(asdict(data), TO_REDACT) if data else None,
        "problems": {
            task_id: coordinator.problem_reasons(task_id)
            for task_id in sorted(coordinator.known_task_ids | set(data.tasks if data else {}))
        },
    }
