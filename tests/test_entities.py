"""Tests of the sensor and binary sensor values."""

from __future__ import annotations

from datetime import timedelta

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import STATE_UNAVAILABLE, STATE_UNKNOWN
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.synology_backup.const import CONF_SCHEDULED_TASKS

from .conftest import FakeDsm, err, ok


async def _refresh(hass: HomeAssistant, entry: MockConfigEntry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_task_sensors(hass: HomeAssistant, init_integration: MockConfigEntry) -> None:
    # Fixture times are local (Europe/Berlin, UTC+1).
    assert hass.states.get("sensor.backup_nas1_last_run").state == "2026-12-09T02:13:37+00:00"
    assert hass.states.get("sensor.backup_nas1_last_success").state == "2026-12-09T02:13:34+00:00"
    assert hass.states.get("sensor.backup_nas1_next_run").state == "2026-12-10T02:00:00+00:00"
    assert hass.states.get("sensor.synology_c2_last_success").state == "2026-12-09T02:01:41+00:00"

    result = hass.states.get("sensor.backup_nas1_last_result")
    assert result.state == "done"
    assert result.attributes["raw_result"] == "done"
    assert result.attributes["error_code"] == 4401

    status = hass.states.get("sensor.backup_nas1_status")
    assert status.state == "waiting"
    assert status.attributes["progress"] is None
    assert status.attributes["state"] == "backupable"

    size = hass.states.get("sensor.backup_nas1_target_size")
    assert size.attributes["unit_of_measurement"] == "GiB"
    assert float(size.state) == pytest.approx(1057021592 / 1024**2, rel=1e-6)
    assert size.attributes["target_online"] is True

    problem = hass.states.get("binary_sensor.backup_nas1_problem")
    assert problem.state == "off"
    assert problem.attributes["reasons"] == []
    assert problem.attributes["stale_after_hours"] == 26
    assert problem.attributes["last_success"] == "2026-12-09T03:13:34+01:00"


async def test_failed_result(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    dsm.status[5]["data"]["last_bkp_result"] = "failed"
    await _refresh(hass, init_integration)
    assert hass.states.get("sensor.backup_nas1_last_result").state == "failed"
    problem = hass.states.get("binary_sensor.backup_nas1_problem")
    assert problem.state == "on"
    assert problem.attributes["reasons"] == ["last_result_not_done"]


async def test_unknown_result_while_running(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    dsm.status[5]["data"].update(
        {"last_bkp_result": "backingup", "status": "backup", "last_bkp_progress": 42}
    )
    await _refresh(hass, init_integration)
    result = hass.states.get("sensor.backup_nas1_last_result")
    assert result.state == "other"
    assert result.attributes["raw_result"] == "backingup"
    status = hass.states.get("sensor.backup_nas1_status")
    assert status.state == "running"
    assert status.attributes["progress"] == 42
    assert status.attributes["raw_status"] == "backup"
    # A running job's interim result is not a failure.
    assert hass.states.get("binary_sensor.backup_nas1_problem").state == "off"


async def test_stale_backup(
    hass: HomeAssistant, init_integration: MockConfigEntry, frozen_now: FrozenDateTimeFactory
) -> None:
    frozen_now.tick(
        timedelta(hours=24)
    )  # 2026-12-10 12:00 UTC, success was 02:13 UTC the day before
    await _refresh(hass, init_integration)
    problem = hass.states.get("binary_sensor.backup_nas1_problem")
    assert problem.state == "on"
    assert problem.attributes["reasons"] == ["no_recent_success"]


async def test_never_successful_and_offline(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    del dsm.status[2]["data"]["last_bkp_success_time"]
    dsm.status[2]["data"]["last_bkp_result"] = "none"
    dsm.targets[2]["data"]["is_online"] = False
    await _refresh(hass, init_integration)
    assert hass.states.get("sensor.synology_c2_last_success").state == STATE_UNKNOWN
    assert hass.states.get("sensor.synology_c2_last_result").state == "none"
    problem = hass.states.get("binary_sensor.synology_c2_problem")
    assert problem.state == "on"
    assert problem.attributes["reasons"] == ["never_successful", "target_offline"]


async def test_no_result_yet(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    del dsm.status[5]["data"]["last_bkp_result"]
    for task in dsm.tasks["data"]["task_list"]:
        task.pop("last_bkp_result", None)
    await _refresh(hass, init_integration)
    assert hass.states.get("sensor.backup_nas1_last_result").state == STATE_UNKNOWN


async def test_snapshot_sensors(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    assert hass.states.get("sensor.ds923_snapshots_share1") is None
    dsm.snapshots["share1"] = ok(
        {
            "snapshots": [
                {"time": "GMT+01-2026.12.08-03.00.00"},
                {"time": "GMT+01-2026.12.09-03.00.00"},
            ],
            "total": 2,
        }
    )
    await _refresh(hass, init_integration)
    assert hass.states.get("sensor.ds923_snapshots_share1").state == "2"
    assert (
        hass.states.get("sensor.ds923_newest_snapshot_share1").state == "2026-12-09T02:00:00+00:00"
    )

    dsm.snapshots["share1"] = err(105)  # share no longer listable
    await _refresh(hass, init_integration)
    assert hass.states.get("sensor.ds923_snapshots_share1").state == STATE_UNAVAILABLE
    assert hass.states.get("sensor.ds923_newest_snapshot_share1").state == STATE_UNAVAILABLE


async def test_scheduled_task_sensors(
    hass: HomeAssistant, init_integration: MockConfigEntry, dsm: FakeDsm
) -> None:
    assert hass.states.get("sensor.ds923_next_run_app_dump") is None
    hass.config_entries.async_update_entry(init_integration, options={CONF_SCHEDULED_TASKS: True})
    await hass.async_block_till_done()

    dump = hass.states.get("sensor.ds923_next_run_app_dump")
    assert dump.state == "2026-12-10T00:00:00+00:00"
    assert dump.attributes["enabled"] is True
    assert dump.attributes["task_type"] == "script"
    portainer = hass.states.get("sensor.ds923_next_run_install_portainer")
    assert portainer.state == STATE_UNKNOWN
    assert portainer.attributes["enabled"] is False
    # Hyper Backup's own scheduler entries are covered by the task devices.
    assert not [
        s
        for s in hass.states.async_entity_ids("sensor")
        if s.startswith("sensor.ds923_next_run_synology")
    ]

    dsm.routes[("SYNO.Core.TaskScheduler", "list")] = lambda _d: ok({"tasks": []})
    await _refresh(hass, init_integration)
    assert hass.states.get("sensor.ds923_next_run_app_dump").state == STATE_UNAVAILABLE
