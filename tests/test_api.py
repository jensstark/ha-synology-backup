"""Tests of the DSM client against the fake DSM."""

from __future__ import annotations

from datetime import UTC, datetime, timedelta, timezone
from typing import Any
from zoneinfo import ZoneInfo

import aiohttp
import pytest

from custom_components.synology_backup.api import (
    BackupTask,
    SynologyApiError,
    SynologyAuthError,
    SynologyBackupApi,
    SynologyConnectionError,
    parse_snapshot_time,
    parse_time,
)

from .conftest import FakeDsm, FakeSession, err, ok

TZ = ZoneInfo("Europe/Berlin")


def make_api(dsm: FakeDsm) -> SynologyBackupApi:
    session: Any = FakeSession(dsm)
    return SynologyBackupApi(session, "nas1.example.lan", 5001, "ha-backup", "pw", tz=TZ)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("2026/12/09 03:13:37", datetime(2026, 12, 9, 3, 13, 37, tzinfo=TZ)),
        ("2026/12/10 03:00", datetime(2026, 12, 10, 3, 0, tzinfo=TZ)),
        ("2026-12-10 01:00", datetime(2026, 12, 10, 1, 0, tzinfo=TZ)),
        ("-", None),
        ("", None),
        (None, None),
        (5, None),
        ("yesterday", None),
    ],
)
def test_parse_time(value: Any, expected: datetime | None) -> None:
    assert parse_time(value, TZ) == expected


def test_parse_snapshot_time() -> None:
    assert parse_snapshot_time({"time": "GMT+01-2026.12.09-03.00.00"}, TZ) == datetime(
        2026, 12, 9, 2, 0, tzinfo=UTC
    )
    assert parse_snapshot_time({"name": "GMT-05:30-2026.12.09-03.00.00"}, TZ) == datetime(
        2026, 12, 9, 3, 0, tzinfo=timezone(-timedelta(hours=5, minutes=30))
    )
    assert parse_snapshot_time({"time": "2026.12.09-03.00.00"}, TZ) == datetime(
        2026, 12, 9, 3, 0, tzinfo=TZ
    )
    assert parse_snapshot_time({"time": 1765249200}, TZ) == datetime(2025, 12, 9, 3, 0, tzinfo=UTC)
    assert parse_snapshot_time({"time": True, "desc": "x"}, TZ) is None
    assert parse_snapshot_time({"time": "no time"}, TZ) is None


async def test_backup_tasks(dsm: FakeDsm) -> None:
    api = make_api(dsm)
    tasks = await api.get_backup_tasks()
    assert set(tasks) == {5, 2}
    task = tasks[5]
    assert task.name == "Backup NAS1"
    assert task.last_run == datetime(2026, 12, 9, 3, 13, 37, tzinfo=TZ)
    assert task.last_success == datetime(2026, 12, 9, 3, 13, 34, tzinfo=TZ)
    assert task.next_run == datetime(2026, 12, 10, 3, 0, tzinfo=TZ)
    assert task.result == "done"
    assert task.status == "none"
    assert not task.running
    assert task.schedule_enabled
    assert task.target_online is True
    assert task.target_used_kib == 1057021592
    assert tasks[2].encrypted is True
    assert tasks[2].target_source_kib == 989973564
    assert dsm.logins == 1


async def test_backup_task_target_error(dsm: FakeDsm) -> None:
    dsm.routes[("SYNO.Backup.Target", "get")] = lambda _d: err(4400)
    tasks = await make_api(dsm).get_backup_tasks()
    assert tasks[5].target_online is None
    assert tasks[5].target_used_kib is None


async def test_backup_task_fallbacks(dsm: FakeDsm) -> None:
    dsm.tasks = ok({"task_list": [{"task_id": 9}, {"name": "no id"}]})
    dsm.status[9] = ok({"task_id": 9, "status": "backup", "last_bkp_progress": "x"})
    dsm.targets[9] = ok({"used_size": "n/a", "is_online": "yes"})
    task: BackupTask = (await make_api(dsm).get_backup_tasks())[9]
    assert task.name == "Task 9"
    assert task.running
    assert task.progress is None
    assert task.target_used_kib is None
    assert task.target_online is None
    assert task.result is None


async def test_no_hyper_backup() -> None:
    dsm = FakeDsm("nas2")
    api = make_api(dsm)
    await api.login()
    assert await api.get_backup_tasks() == {}
    assert not api.has_api("SYNO.Backup.Task")


async def test_snapshots(dsm: FakeDsm) -> None:
    dsm.snapshots["share1"] = ok(
        {
            "snapshots": [
                {"time": "GMT+01-2026.12.08-03.00.00"},
                {"time": "GMT+01-2026.12.09-03.00.00"},
                "garbage",
            ],
            "total": 2,
        }
    )
    dsm.snapshots["share2"] = ok({"snapshots": [{"desc": "no time"}]})
    dsm.snapshots["share3"] = err(105)
    snaps = await make_api(dsm).get_snapshots()
    assert snaps["share1"].count == 2
    assert snaps["share1"].newest == datetime(2026, 12, 9, 2, 0, tzinfo=UTC)
    assert snaps["share2"].count == 1
    assert snaps["share2"].newest is None
    assert "share3" not in snaps
    assert snaps["share4"].count == 0


async def test_snapshots_without_api(dsm: FakeDsm) -> None:
    del dsm.api_info["data"]["SYNO.Core.Share.Snapshot"]
    api = make_api(dsm)
    await api.login()
    assert await api.get_snapshots() == {}


async def test_scheduled_tasks(dsm: FakeDsm) -> None:
    tasks = await make_api(dsm).get_scheduled_tasks()
    assert tasks[14].name == "App Dump"
    assert tasks[14].task_type == "script"
    assert tasks[14].enabled
    assert tasks[14].next_run == datetime(2026, 12, 10, 1, 0, tzinfo=TZ)
    assert tasks[14].app_name is None
    assert tasks[12].app_name == "Hyper Backup"
    assert tasks[7].next_run is None
    assert not tasks[7].enabled


async def test_scheduled_tasks_odd_entries(dsm: FakeDsm) -> None:
    dsm.routes[("SYNO.Core.TaskScheduler", "list")] = lambda _d: ok(
        {"tasks": [{"name": "no id"}, {"id": 3}]}
    )
    tasks = await make_api(dsm).get_scheduled_tasks()
    assert list(tasks) == [3]
    assert tasks[3].name == "Task 3"


async def test_scheduled_tasks_without_api(dsm: FakeDsm) -> None:
    del dsm.api_info["data"]["SYNO.Core.TaskScheduler"]
    api = make_api(dsm)
    await api.login()
    assert await api.get_scheduled_tasks() == {}


async def test_info(dsm: FakeDsm) -> None:
    info = await make_api(dsm).get_info()
    assert info.model == "DS923+"
    assert info.serial == "SERIAL0001"
    assert info.version == "DSM 7.4.1-90080 Update 2"
    dsm.routes[("SYNO.DSM.Info", "getinfo")] = lambda _d: ok({"version": "90080"})
    info = await make_api(dsm).get_info()
    assert info.model == "Synology NAS"
    assert info.serial == ""
    assert info.version == "90080"


@pytest.mark.parametrize(
    ("code", "reason"),
    [
        (400, "invalid_auth"),
        (401, "account_disabled"),
        (402, "permission_denied"),
        (403, "two_factor"),
        (406, "two_factor"),
        (407, "ip_blocked"),
        (410, "password_expired"),
        (999, "invalid_auth"),
    ],
)
async def test_login_refused(dsm: FakeDsm, code: int, reason: str) -> None:
    dsm.login_answer = err(code)
    with pytest.raises(SynologyAuthError) as exc:
        await make_api(dsm).login()
    assert exc.value.code == code
    assert exc.value.reason == reason


async def test_login_without_sid(dsm: FakeDsm) -> None:
    dsm.login_answer = ok({})
    with pytest.raises(SynologyConnectionError):
        await make_api(dsm).login()


async def test_session_expired_relogin(dsm: FakeDsm) -> None:
    api = make_api(dsm)
    await api.login()
    dsm.sids.clear()
    assert await api.get_info()
    assert dsm.logins == 2


async def test_session_error_twice(dsm: FakeDsm) -> None:
    dsm.routes[("SYNO.DSM.Info", "getinfo")] = lambda _d: err(106)
    with pytest.raises(SynologyApiError) as exc:
        await make_api(dsm).get_info()
    assert exc.value.code == 106
    assert dsm.logins == 2


async def test_api_error(dsm: FakeDsm) -> None:
    dsm.routes[("SYNO.Backup.Task", "list")] = lambda _d: err(105)
    with pytest.raises(SynologyApiError) as exc:
        await make_api(dsm).get_backup_tasks()
    assert exc.value.code == 105
    assert exc.value.api == "SYNO.Backup.Task"
    assert exc.value.method == "list"


async def test_non_dict_data(dsm: FakeDsm) -> None:
    dsm.routes[("SYNO.DSM.Info", "getinfo")] = lambda _d: ok([1, 2])
    info = await make_api(dsm).get_info()
    assert info.model == "Synology NAS"


@pytest.mark.parametrize(
    "setup",
    [
        lambda d: setattr(d, "raise_error", aiohttp.ClientError("boom")),
        lambda d: setattr(d, "raise_error", TimeoutError()),
        lambda d: setattr(d, "http_status", 500),
        lambda d: setattr(d, "raw_text", "<html>"),
        lambda d: setattr(d, "raw_text", "[1]"),
        lambda d: setattr(d, "api_info", err(100)),
    ],
)
async def test_connection_errors(dsm: FakeDsm, setup: Any) -> None:
    setup(dsm)
    with pytest.raises(SynologyConnectionError):
        await make_api(dsm).login()


async def test_logout(dsm: FakeDsm) -> None:
    api = make_api(dsm)
    await api.logout()  # not logged in: nothing sent
    assert dsm.logouts == 0
    await api.login()
    assert api.logged_in
    await api.logout()
    assert dsm.logouts == 1
    assert not api.logged_in


async def test_logout_error_ignored(dsm: FakeDsm) -> None:
    api = make_api(dsm)
    await api.login()
    dsm.raise_error = aiohttp.ClientError("gone")
    await api.logout()
    assert not api.logged_in
