"""Tests of the diagnostics."""

from __future__ import annotations

import json

from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry
from pytest_homeassistant_custom_component.components.diagnostics import (
    get_diagnostics_for_config_entry,
)
from pytest_homeassistant_custom_component.typing import ClientSessionGenerator

from .conftest import SERIAL


async def test_diagnostics(
    hass: HomeAssistant,
    hass_client: ClientSessionGenerator,
    init_integration: MockConfigEntry,
) -> None:
    diag = await get_diagnostics_for_config_entry(hass, hass_client, init_integration)
    text = json.dumps(diag)
    assert "secret-password" not in text
    assert "ha-backup" not in text
    assert "nas1.example.lan" not in text
    assert SERIAL not in text
    assert diag["entry"]["data"]["password"] == "**REDACTED**"
    assert diag["last_update_success"] is True
    assert diag["known_task_ids"] == [2, 5]
    assert diag["problems"] == {"2": [], "5": []}
    assert diag["data"]["info"]["model"] == "DS923+"
    assert diag["data"]["tasks"]["5"]["name"] == "Backup NAS1"
