"""Fixtures for the Synology Backup tests: a fake DSM behind a fake aiohttp session."""

from __future__ import annotations

from collections.abc import Callable, Generator
import copy
import json
from pathlib import Path
from typing import Any
from unittest.mock import patch

from freezegun.api import FrozenDateTimeFactory
from homeassistant.const import (
    CONF_HOST,
    CONF_PASSWORD,
    CONF_PORT,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.synology_backup.const import DOMAIN

FIXTURES = Path(__file__).parent / "fixtures"
SERIAL = "SERIAL0001"
ENTRY_DATA: dict[str, Any] = {
    CONF_HOST: "nas1.example.lan",
    CONF_PORT: 5001,
    CONF_VERIFY_SSL: True,
    CONF_USERNAME: "ha-backup",
    CONF_PASSWORD: "secret-password",
}


def load(name: str) -> dict[str, Any]:
    """Load a fixture (an anonymized real DSM answer)."""
    data: dict[str, Any] = json.loads((FIXTURES / f"{name}.json").read_text(encoding="utf-8"))
    return data


def ok(data: Any) -> dict[str, Any]:
    """A successful DSM answer."""
    return {"success": True, "data": data}


def err(code: int) -> dict[str, Any]:
    """A failed DSM answer."""
    return {"success": False, "error": {"code": code}}


Handler = Callable[[dict[str, str]], dict[str, Any]]


class FakeDsm:
    """Answers DSM web API calls from fixtures; tests change ``routes`` to simulate cases."""

    def __init__(self, nas: str = "nas1") -> None:
        """Set up the answers of nas1 (Hyper Backup) or nas2 (no Hyper Backup)."""
        info = load(f"{nas}_api_info_relevant")
        info["data"]["SYNO.DSM.Info"] = {"path": "entry.cgi", "minVersion": 1, "maxVersion": 2}
        self.api_info = info
        self.login_answer: dict[str, Any] | None = None
        self.raise_error: Exception | None = None
        self.http_status = 200
        self.raw_text: str | None = None
        self.sids: set[str] = set()
        self.logins = 0
        self.logouts = 0
        self.calls: list[tuple[str, str]] = []
        self.snapshots: dict[str, dict[str, Any]] = {}
        model = "DS923+" if nas == "nas1" else "DS124"
        self.routes: dict[tuple[str, str], Handler] = {
            ("SYNO.DSM.Info", "getinfo"): lambda _d: ok(
                {"model": model, "serial": SERIAL, "version_string": "DSM 7.4.1-90080 Update 2"}
            ),
            ("SYNO.Core.Share", "list"): lambda _d: load(f"{nas}_share_list"),
            ("SYNO.Core.Share.Snapshot", "list"): self._snapshots,
            ("SYNO.Core.TaskScheduler", "list"): lambda _d: load(f"{nas}_taskscheduler_list"),
        }
        if nas == "nas1":
            self.tasks = load("nas1_backup_task_list")
            self.status = {t: load(f"nas1_backup_task_status_{t}") for t in (5, 2)}
            self.targets = {t: load(f"nas1_backup_target_get_{t}") for t in (5, 2)}
            self.routes.update(
                {
                    ("SYNO.Backup.Task", "list"): lambda _d: self.tasks,
                    ("SYNO.Backup.Task", "status"): lambda d: self.status[int(d["task_id"])],
                    ("SYNO.Backup.Target", "get"): lambda d: self.targets[int(d["task_id"])],
                }
            )

    def _snapshots(self, data: dict[str, str]) -> dict[str, Any]:
        return self.snapshots.get(data["name"], ok({"snapshots": [], "total": 0}))

    def handle(self, path: str, data: dict[str, Any]) -> dict[str, Any]:
        """Answer one request."""
        form = {k: str(v) for k, v in data.items()}
        if path.endswith("query.cgi"):
            return self.api_info
        api, method = form["api"], form["method"]
        self.calls.append((api, method))
        if api == "SYNO.API.Auth" and method == "login":
            if self.login_answer is not None:
                return self.login_answer
            self.logins += 1
            sid = f"sid{self.logins}"
            self.sids.add(sid)
            return ok({"sid": sid, "synotoken": "token", "device_id": "dev"})
        if api == "SYNO.API.Auth" and method == "logout":
            self.logouts += 1
            self.sids.discard(form.get("_sid", ""))
            return ok({})
        if form.get("_sid") not in self.sids:
            return err(119)
        handler = self.routes.get((api, method))
        return handler(form) if handler else err(103)


class FakeResponse:
    """Minimal aiohttp response."""

    def __init__(self, status: int, text: str) -> None:
        """Store status and body."""
        self.status = status
        self._text = text

    async def text(self) -> str:
        """Return the body."""
        return self._text

    async def __aenter__(self) -> FakeResponse:
        """Enter the context."""
        return self

    async def __aexit__(self, *args: object) -> None:
        """Leave the context."""


class FakeSession:
    """Minimal aiohttp session that sends everything to a FakeDsm."""

    def __init__(self, dsm: FakeDsm) -> None:
        """Bind to the fake NAS."""
        self.dsm = dsm

    def post(self, url: str, data: dict[str, Any], **_kwargs: Any) -> FakeResponse:
        """Answer a POST."""
        if self.dsm.raise_error is not None:
            raise self.dsm.raise_error
        if self.dsm.raw_text is not None:
            return FakeResponse(self.dsm.http_status, self.dsm.raw_text)
        body = self.dsm.handle(url, copy.deepcopy(data))
        return FakeResponse(self.dsm.http_status, json.dumps(body))


NOW = "2026-12-09 12:00:00+00:00"


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Enable custom integrations."""


@pytest.fixture(autouse=True)
def frozen_now(freezer: FrozenDateTimeFactory) -> FrozenDateTimeFactory:
    """The fixtures were recorded on 2026-12-09; the last backups ran that night."""
    freezer.move_to(NOW)
    return freezer


@pytest.fixture
def dsm() -> FakeDsm:
    """The fake DS923+ with two Hyper Backup tasks."""
    return FakeDsm("nas1")


@pytest.fixture
def fake_session(dsm: FakeDsm) -> Generator[FakeSession]:
    """Route the integration's HTTP requests to the fake DSM."""
    session = FakeSession(dsm)
    with (
        patch(
            "custom_components.synology_backup.async_get_clientsession",
            return_value=session,
        ),
        patch(
            "custom_components.synology_backup.config_flow.async_get_clientsession",
            return_value=session,
        ),
    ):
        yield session


@pytest.fixture
def mock_config_entry() -> MockConfigEntry:
    """A config entry for the DS923+."""
    return MockConfigEntry(
        domain=DOMAIN,
        title="DS923+",
        unique_id=SERIAL,
        data=dict(ENTRY_DATA),
    )


@pytest.fixture
async def init_integration(
    hass: HomeAssistant, mock_config_entry: MockConfigEntry, fake_session: FakeSession
) -> MockConfigEntry:
    """Set up the integration against the fake DS923+."""
    await hass.config.async_set_time_zone("Europe/Berlin")
    mock_config_entry.add_to_hass(hass)
    assert await hass.config_entries.async_setup(mock_config_entry.entry_id)
    await hass.async_block_till_done()
    return mock_config_entry
