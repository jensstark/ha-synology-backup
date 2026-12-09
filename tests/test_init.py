"""Tests of setup, unload, errors, reauth, repair issue and task devices."""

from __future__ import annotations

from typing import Any

from homeassistant.config_entries import SOURCE_REAUTH, ConfigEntryState
from homeassistant.const import STATE_ON, STATE_UNAVAILABLE
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, issue_registry as ir
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.synology_backup import async_remove_config_entry_device
from custom_components.synology_backup.const import CONF_STALE_HOURS, DOMAIN

from .conftest import SERIAL, FakeDsm, FakeSession, err, ok


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_setup_and_unload(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    entry = init_integration
    assert entry.state is ConfigEntryState.LOADED
    assert hass.states.get("binary_sensor.backup_nas1_problem").state == "off"
    assert hass.states.get("binary_sensor.synology_c2_problem").state == "off"

    devices = dr.async_get(hass)
    nas = devices.async_get_device_by_identifier((DOMAIN, SERIAL), entry.entry_id)
    assert nas is not None
    assert nas.model == "DS923+"
    assert nas.sw_version == "DSM 7.4.1-90080 Update 2"
    task = devices.async_get_device_by_identifier((DOMAIN, f"{SERIAL}_task_5"), entry.entry_id)
    assert task is not None
    assert task.name == "Backup NAS1"
    assert task.via_device_id == nas.id

    assert await hass.config_entries.async_unload(entry.entry_id)
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.NOT_LOADED
    assert dsm.logouts == 1


async def test_setup_auth_failed(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_session: FakeSession,
    dsm: FakeDsm,
) -> None:
    dsm.login_answer = err(400)
    mock_config_entry.add_to_hass(hass)
    assert not await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    assert mock_config_entry.state is ConfigEntryState.SETUP_ERROR
    flows = hass.config_entries.flow.async_progress()
    assert any(f["context"]["source"] == SOURCE_REAUTH for f in flows)
    issue_id = f"auth_failed_{mock_config_entry.entry_id}"
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None


async def test_auth_issue_cleared(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    entry = init_integration
    issue_id = f"auth_failed_{entry.entry_id}"
    dsm.sids.clear()
    dsm.login_answer = err(400)
    await _refresh(hass, entry)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is not None
    assert hass.states.get("binary_sensor.backup_nas1_problem").state == STATE_UNAVAILABLE

    dsm.login_answer = None
    await _refresh(hass, entry)
    assert ir.async_get(hass).async_get_issue(DOMAIN, issue_id) is None
    assert hass.states.get("binary_sensor.backup_nas1_problem").state == "off"


async def test_setup_retry_on_connection_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_session: FakeSession,
    dsm: FakeDsm,
) -> None:
    dsm.http_status = 502
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_setup_retry_on_api_error(
    hass: HomeAssistant,
    mock_config_entry: MockConfigEntry,
    fake_session: FakeSession,
    dsm: FakeDsm,
) -> None:
    dsm.routes[("SYNO.Backup.Task", "list")] = lambda _d: err(105)
    mock_config_entry.add_to_hass(hass)
    await hass.config_entries.async_setup(mock_config_entry.entry_id)
    assert mock_config_entry.state is ConfigEntryState.SETUP_RETRY


async def test_options_reload(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    entry = init_integration
    hass.config_entries.async_update_entry(entry, options={CONF_STALE_HOURS: 1})
    await hass.async_block_till_done()
    assert entry.state is ConfigEntryState.LOADED
    assert dsm.logouts == 1  # the old session was closed by the reload
    state = hass.states.get("binary_sensor.backup_nas1_problem")
    assert state.state == STATE_ON
    assert state.attributes["reasons"] == ["no_recent_success"]
    assert state.attributes["stale_after_hours"] == 1


async def test_missing_task_and_device_removal(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    entry = init_integration
    dsm.tasks["data"]["task_list"] = [
        t for t in dsm.tasks["data"]["task_list"] if t["task_id"] != 2
    ]
    await _refresh(hass, entry)

    problem = hass.states.get("binary_sensor.synology_c2_problem")
    assert problem.state == STATE_ON
    assert problem.attributes["reasons"] == ["task_missing"]
    assert problem.attributes["last_success"] is None
    assert hass.states.get("sensor.synology_c2_last_run").state == STATE_UNAVAILABLE

    devices = dr.async_get(hass)
    gone = devices.async_get_device_by_identifier((DOMAIN, f"{SERIAL}_task_2"), entry.entry_id)
    present = devices.async_get_device_by_identifier((DOMAIN, f"{SERIAL}_task_5"), entry.entry_id)
    nas = devices.async_get_device_by_identifier((DOMAIN, SERIAL), entry.entry_id)
    assert not await async_remove_config_entry_device(hass, entry, present)
    assert not await async_remove_config_entry_device(hass, entry, nas)
    assert await async_remove_config_entry_device(hass, entry, gone)
    assert 2 not in entry.runtime_data.known_task_ids


async def test_missing_task_survives_restart(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    entry = init_integration
    assert await hass.config_entries.async_unload(entry.entry_id)
    dsm.tasks["data"]["task_list"] = [
        t for t in dsm.tasks["data"]["task_list"] if t["task_id"] != 2
    ]
    assert await hass.config_entries.async_setup(entry.entry_id)
    await hass.async_block_till_done()

    problem = hass.states.get("binary_sensor.synology_c2_problem")
    assert problem.state == STATE_ON
    assert problem.attributes["reasons"] == ["task_missing"]
    device = dr.async_get(hass).async_get_device_by_identifier(
        (DOMAIN, f"{SERIAL}_task_2"), entry.entry_id
    )
    assert device.name == "Synology C2"


async def test_new_task_is_added(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    entry = init_integration
    new: dict[str, Any] = {
        "task_id": 7,
        "name": "USB Copy",
        "last_bkp_result": "done",
        "last_bkp_time": "2026/12/09 04:00:00",
        "next_bkp_time": "2026/12/10 04:00",
        "status": "none",
    }
    dsm.tasks["data"]["task_list"].append(new)
    dsm.status[7] = ok({**new, "last_bkp_success_time": "2026/12/09 04:00:00"})
    dsm.targets[7] = ok({"is_online": True, "used_size": 1024})
    await _refresh(hass, entry)
    assert hass.states.get("binary_sensor.usb_copy_problem").state == "off"
    assert hass.states.get("sensor.usb_copy_last_result").state == "done"
