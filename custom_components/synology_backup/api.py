"""Read-only client for the Synology DSM web API (Hyper Backup, snapshots, task scheduler).

Only ``list``, ``status``, ``get`` and ``getinfo`` methods are called; nothing is started,
changed or deleted on the NAS.
"""

from __future__ import annotations

import asyncio
from dataclasses import dataclass, field
from datetime import UTC, datetime, timedelta, timezone, tzinfo
import json
import logging
import re
from typing import Any

import aiohttp

_LOGGER = logging.getLogger(__name__)

SESSION_NAME = "HomeAssistantSynologyBackup"
REQUEST_TIMEOUT = 30
SNAPSHOT_CONCURRENCY = 4

API_INFO = "SYNO.API.Info"
API_AUTH = "SYNO.API.Auth"
API_DSM_INFO = "SYNO.DSM.Info"
API_BACKUP_TASK = "SYNO.Backup.Task"
API_BACKUP_TARGET = "SYNO.Backup.Target"
API_SHARE = "SYNO.Core.Share"
API_SNAPSHOT = "SYNO.Core.Share.Snapshot"
API_TASK_SCHEDULER = "SYNO.Core.TaskScheduler"

# Error codes of SYNO.API.Auth login.
AUTH_INVALID = 400
AUTH_DISABLED = 401
AUTH_PERMISSION = 402
AUTH_TWO_FACTOR = frozenset({403, 404, 406})
AUTH_BLOCKED = 407
AUTH_EXPIRED = frozenset({408, 409, 410})
# Common error codes of all APIs.
ERR_NO_PERMISSION = 105
ERR_SESSION = frozenset({106, 107, 119})

TASK_ADDITIONAL = [
    "last_bkp_time",
    "next_bkp_time",
    "last_bkp_result",
    "is_modified",
    "last_bkp_progress",
]
TARGET_ADDITIONAL = ["is_online", "used_size"]

_TIME_FORMATS = ("%Y/%m/%d %H:%M:%S", "%Y/%m/%d %H:%M", "%Y-%m-%d %H:%M:%S", "%Y-%m-%d %H:%M")
_SNAP_TIME = re.compile(
    r"(?:GMT(?P<sign>[+-])(?P<oh>\d{1,2}):?(?P<om>\d{2})?-)?"
    r"(?P<y>\d{4})\.(?P<mo>\d{2})\.(?P<d>\d{2})-(?P<h>\d{2})\.(?P<mi>\d{2})\.(?P<s>\d{2})"
)


class SynologyError(Exception):
    """Base error of the client."""


class SynologyConnectionError(SynologyError):
    """The NAS could not be reached or answered with something other than DSM JSON."""


class SynologyApiError(SynologyError):
    """DSM answered with success=false."""

    def __init__(self, api: str, method: str, code: int) -> None:
        """Store API, method and DSM error code."""
        super().__init__(f"{api}.{method} failed with DSM error {code}")
        self.api = api
        self.method = method
        self.code = code


class SynologyAuthError(SynologyError):
    """Login was refused (wrong credentials, disabled account, 2FA, blocked IP...)."""

    def __init__(self, code: int) -> None:
        """Store the DSM login error code."""
        super().__init__(f"DSM login failed with error {code}")
        self.code = code

    @property
    def reason(self) -> str:
        """Translation key for the config flow."""
        if self.code == AUTH_DISABLED:
            return "account_disabled"
        if self.code == AUTH_PERMISSION:
            return "permission_denied"
        if self.code in AUTH_TWO_FACTOR:
            return "two_factor"
        if self.code == AUTH_BLOCKED:
            return "ip_blocked"
        if self.code in AUTH_EXPIRED:
            return "password_expired"
        return "invalid_auth"


@dataclass(frozen=True)
class DsmInfo:
    """Model, serial number and DSM version of the NAS."""

    model: str
    serial: str
    version: str


@dataclass(frozen=True)
class BackupTask:
    """One Hyper Backup task with its last/next run and target."""

    task_id: int
    name: str
    last_run: datetime | None
    last_success: datetime | None
    next_run: datetime | None
    result: str | None
    status: str | None
    state: str | None
    progress: int | None
    error_code: int | None
    schedule_enabled: bool
    task_type: str | None
    target_online: bool | None
    target_used_kib: int | None
    target_source_kib: int | None
    encrypted: bool | None

    @property
    def running(self) -> bool:
        """Whether a backup (or a related job like version deletion) is active."""
        return bool(self.status) and self.status != "none"


@dataclass(frozen=True)
class ShareSnapshots:
    """Snapshots of one shared folder."""

    share: str
    count: int
    newest: datetime | None


@dataclass(frozen=True)
class ScheduledTask:
    """A task of the DSM task scheduler (no last run or result available via the API)."""

    task_id: int
    name: str
    task_type: str
    enabled: bool
    next_run: datetime | None
    app_name: str | None


@dataclass
class SynologyBackupData:
    """Everything one update returns."""

    info: DsmInfo
    hyper_backup: bool
    tasks: dict[int, BackupTask] = field(default_factory=dict)
    snapshots: dict[str, ShareSnapshots] = field(default_factory=dict)
    scheduled: dict[int, ScheduledTask] = field(default_factory=dict)


def parse_time(value: object, tz: tzinfo) -> datetime | None:
    """Parse a DSM time ("2026/12/09 03:13:37", "2026-12-10 03:00") in the NAS time zone."""
    if not isinstance(value, str) or not value.strip() or value.strip() == "-":
        return None
    text = value.strip()
    for fmt in _TIME_FORMATS:
        try:
            return datetime.strptime(text, fmt).replace(tzinfo=tz)
        except ValueError:
            continue
    return None


def parse_snapshot_time(snapshot: dict[str, Any], tz: tzinfo) -> datetime | None:
    """Return the creation time of a snapshot.

    DSM names snapshots like ``GMT+01-2026.12.09-03.00.00``; some versions also
    return a Unix time. Both are accepted.
    """
    for key in ("time", "snapshot_time", "create_time", "name"):
        value = snapshot.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool) and value > 0:
            return datetime.fromtimestamp(value, tz=UTC)
        if isinstance(value, str) and (match := _SNAP_TIME.search(value)):
            zone: tzinfo = tz
            if match["sign"]:
                offset = timedelta(hours=int(match["oh"]), minutes=int(match["om"] or 0))
                zone = timezone(offset if match["sign"] == "+" else -offset)
            return datetime(
                int(match["y"]),
                int(match["mo"]),
                int(match["d"]),
                int(match["h"]),
                int(match["mi"]),
                int(match["s"]),
                tzinfo=zone,
            )
    return None


def _int(value: object) -> int | None:
    if isinstance(value, bool) or not isinstance(value, (int, float, str)):
        return None
    try:
        return int(value)
    except ValueError:
        return None


def _bool(value: object) -> bool | None:
    return value if isinstance(value, bool) else None


class SynologyBackupApi:
    """A logged-in DSM session that is reused until it expires."""

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str,
        port: int,
        username: str,
        password: str,
        *,
        tz: tzinfo,
    ) -> None:
        """Initialize the client; nothing is sent yet."""
        self._session = session
        self._base = f"https://{host}:{port}/webapi/"
        self._username = username
        self._password = password
        self._tz = tz
        self._apis: dict[str, dict[str, Any]] = {}
        self._sid: str | None = None
        self._lock = asyncio.Lock()

    @property
    def logged_in(self) -> bool:
        """Whether a session ID is held."""
        return self._sid is not None

    def has_api(self, api: str) -> bool:
        """Whether the NAS offers an API (known after login)."""
        return api in self._apis

    async def _offers(self, api: str) -> bool:
        """Log in if needed (which discovers the APIs), then check for an API."""
        async with self._lock:
            if self._sid is None:
                await self._login()
        return self.has_api(api)

    async def _post(self, path: str, data: dict[str, Any]) -> dict[str, Any]:
        try:
            async with self._session.post(
                self._base + path,
                data=data,
                timeout=aiohttp.ClientTimeout(total=REQUEST_TIMEOUT),
            ) as resp:
                if resp.status != 200:
                    raise SynologyConnectionError(f"HTTP {resp.status} from {path}")
                text = await resp.text()
        except (aiohttp.ClientError, TimeoutError) as err:
            raise SynologyConnectionError(str(err) or type(err).__name__) from err
        try:
            body = json.loads(text)
        except ValueError as err:
            raise SynologyConnectionError("Response is not JSON") from err
        if not isinstance(body, dict):
            raise SynologyConnectionError("Response is not a JSON object")
        return body

    async def _discover(self) -> None:
        body = await self._post(
            "query.cgi",
            {"api": API_INFO, "version": 1, "method": "query", "query": "all"},
        )
        if not body.get("success") or not isinstance(body.get("data"), dict):
            raise SynologyConnectionError("SYNO.API.Info query failed")
        self._apis = body["data"]

    def _path(self, api: str) -> str:
        return str(self._apis.get(api, {}).get("path", "entry.cgi"))

    async def login(self) -> None:
        """Discover the APIs and log in (raises SynologyAuthError on refusal)."""
        async with self._lock:
            await self._login()

    async def _login(self) -> None:
        if not self._apis:
            await self._discover()
        max_version = int(self._apis.get(API_AUTH, {}).get("maxVersion", 6))
        body = await self._post(
            self._path(API_AUTH),
            {
                "api": API_AUTH,
                "version": min(max_version, 7),
                "method": "login",
                "account": self._username,
                "passwd": self._password,
                "session": SESSION_NAME,
                "format": "sid",
            },
        )
        if not body.get("success"):
            raise SynologyAuthError(_int((body.get("error") or {}).get("code")) or 0)
        sid = (body.get("data") or {}).get("sid")
        if not sid:
            raise SynologyConnectionError("Login answered without a session ID")
        self._sid = str(sid)

    async def logout(self) -> None:
        """End the session; errors are ignored (the NAS may be gone)."""
        async with self._lock:
            sid, self._sid = self._sid, None
        if sid is None:
            return
        try:
            await self._post(
                self._path(API_AUTH),
                {
                    "api": API_AUTH,
                    "version": 6,
                    "method": "logout",
                    "session": SESSION_NAME,
                    "_sid": sid,
                },
            )
        except SynologyError as err:
            _LOGGER.debug("Logout failed: %s", err)

    async def request(
        self, api: str, method: str, version: int, **params: object
    ) -> dict[str, Any]:
        """Call an API method and return its data; logs in again once if the session expired."""
        for attempt in (1, 2):
            async with self._lock:
                if self._sid is None:
                    await self._login()
                sid = self._sid
            data: dict[str, Any] = {"api": api, "version": version, "method": method, "_sid": sid}
            for key, value in params.items():
                data[key] = json.dumps(value) if isinstance(value, (list, dict, bool)) else value
            body = await self._post(self._path(api), data)
            if body.get("success"):
                result = body.get("data")
                return result if isinstance(result, dict) else {}
            code = _int((body.get("error") or {}).get("code")) or 0
            if code in ERR_SESSION and attempt == 1:
                async with self._lock:
                    if self._sid == sid:
                        self._sid = None
                continue
            raise SynologyApiError(api, method, code)
        raise SynologyApiError(api, method, 0)  # pragma: no cover - loop always returns or raises

    async def get_info(self) -> DsmInfo:
        """Model, serial and DSM version."""
        data = await self.request(API_DSM_INFO, "getinfo", 2)
        return DsmInfo(
            model=str(data.get("model") or "Synology NAS"),
            serial=str(data.get("serial") or ""),
            version=str(data.get("version_string") or data.get("version") or ""),
        )

    async def get_backup_tasks(self) -> dict[int, BackupTask]:
        """All Hyper Backup tasks with status and target (empty without Hyper Backup)."""
        if not await self._offers(API_BACKUP_TASK):
            return {}
        listing = await self.request(API_BACKUP_TASK, "list", 1, additional=TASK_ADDITIONAL)
        raw_tasks = [
            t for t in listing.get("task_list") or [] if _int(t.get("task_id")) is not None
        ]
        details = await asyncio.gather(*(self._task_details(int(t["task_id"])) for t in raw_tasks))
        tasks: dict[int, BackupTask] = {}
        for raw, (status, target) in zip(raw_tasks, details, strict=True):
            task = self._build_task(raw, status, target)
            tasks[task.task_id] = task
        return tasks

    async def _task_details(self, task_id: int) -> tuple[dict[str, Any], dict[str, Any]]:
        status = await self.request(
            API_BACKUP_TASK,
            "status",
            1,
            task_id=task_id,
            blOnline=False,
            additional=TASK_ADDITIONAL,
        )
        try:
            target = await self.request(
                API_BACKUP_TARGET, "get", 1, task_id=task_id, additional=TARGET_ADDITIONAL
            )
        except SynologyApiError as err:
            # An unreachable target must not hide the task itself.
            _LOGGER.debug("Target of task %s not available: %s", task_id, err)
            target = {}
        return status, target

    def _build_task(
        self, raw: dict[str, Any], status: dict[str, Any], target: dict[str, Any]
    ) -> BackupTask:
        merged = {**raw, **status}
        schedule = merged.get("schedule") or {}
        return BackupTask(
            task_id=int(merged["task_id"]),
            name=str(merged.get("name") or f"Task {merged['task_id']}"),
            last_run=parse_time(
                merged.get("last_bkp_end_time") or merged.get("last_bkp_time"), self._tz
            ),
            last_success=parse_time(merged.get("last_bkp_success_time"), self._tz),
            next_run=parse_time(merged.get("next_bkp_time"), self._tz),
            result=str(merged["last_bkp_result"]) if merged.get("last_bkp_result") else None,
            status=str(merged["status"]) if merged.get("status") else None,
            state=str(merged["state"]) if merged.get("state") else None,
            progress=_int(merged.get("last_bkp_progress")),
            error_code=_int(merged.get("last_bkp_error_code")),
            schedule_enabled=bool(schedule.get("schedule_enable", False)),
            task_type=str(merged["type"]) if merged.get("type") else None,
            target_online=_bool(target.get("is_online")),
            target_used_kib=_int(target.get("used_size")),
            target_source_kib=_int(target.get("source_size")),
            encrypted=_bool(merged.get("data_enc")),
        )

    async def get_snapshots(self) -> dict[str, ShareSnapshots]:
        """Snapshot count and newest snapshot of every shared folder."""
        if not await self._offers(API_SNAPSHOT):
            return {}
        listing = await self.request(API_SHARE, "list", 1)
        names = [str(s["name"]) for s in listing.get("shares") or [] if s.get("name")]
        semaphore = asyncio.Semaphore(SNAPSHOT_CONCURRENCY)

        async def one(name: str) -> ShareSnapshots | None:
            async with semaphore:
                try:
                    data = await self.request(API_SNAPSHOT, "list", 1, name=name)
                except SynologyApiError as err:
                    _LOGGER.debug("No snapshots for %s: %s", name, err)
                    return None
            snaps = [s for s in data.get("snapshots") or [] if isinstance(s, dict)]
            times = [t for s in snaps if (t := parse_snapshot_time(s, self._tz)) is not None]
            total = _int(data.get("total"))
            return ShareSnapshots(
                share=name,
                count=total if total is not None else len(snaps),
                newest=max(times) if times else None,
            )

        results = await asyncio.gather(*(one(n) for n in names))
        return {r.share: r for r in results if r is not None}

    async def get_scheduled_tasks(self) -> dict[int, ScheduledTask]:
        """Tasks of the DSM task scheduler (script and other user tasks)."""
        if not await self._offers(API_TASK_SCHEDULER):
            return {}
        data = await self.request(API_TASK_SCHEDULER, "list", 3, offset=0, limit=200)
        tasks: dict[int, ScheduledTask] = {}
        for raw in data.get("tasks") or []:
            task_id = _int(raw.get("id"))
            if task_id is None:
                continue
            tasks[task_id] = ScheduledTask(
                task_id=task_id,
                name=str(raw.get("name") or f"Task {task_id}"),
                task_type=str(raw.get("type") or ""),
                enabled=bool(raw.get("enable", False)),
                next_run=parse_time(raw.get("next_trigger_time"), self._tz),
                app_name=str(raw["app_name"]) if raw.get("app_name") else None,
            )
        return tasks
