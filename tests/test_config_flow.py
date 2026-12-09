"""Tests of the config, reauth and options flows."""

from __future__ import annotations

from collections.abc import Generator
from typing import Any
from unittest.mock import MagicMock, patch

import aiohttp
from homeassistant.config_entries import SOURCE_USER
from homeassistant.const import CONF_PASSWORD, CONF_USERNAME
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from homeassistant.helpers import config_validation as cv
import probatio
import pytest
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.synology_backup.const import (
    CONF_SCAN_INTERVAL_MINUTES,
    CONF_SCHEDULED_TASKS,
    CONF_STALE_HOURS,
    DOMAIN,
)

from .conftest import ENTRY_DATA, SERIAL, FakeDsm, FakeSession, err, ok


@pytest.fixture(autouse=True)
def mock_setup_entry() -> Generator[None]:
    """Skip the real setup after the flow."""
    with patch("custom_components.synology_backup.async_setup_entry", return_value=True):
        yield


async def _start(hass: HomeAssistant) -> Any:
    return await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})


async def test_user_flow(hass: HomeAssistant, fake_session: FakeSession, dsm: FakeDsm) -> None:
    result = await _start(hass)
    assert result["type"] is FlowResultType.FORM
    assert result["step_id"] == "user"
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {**ENTRY_DATA, "host": " nas1.example.lan "}
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == "DS923+"
    assert result["data"] == ENTRY_DATA
    assert result["result"].unique_id == SERIAL
    assert dsm.logouts == 1


async def test_credentials_are_secret_fields(hass: HomeAssistant) -> None:
    """Secret keys keep name, default and selector for the frontend."""
    result = await _start(hass)
    fields = {
        f["name"]: f
        for f in probatio.to_field_list(
            result["data_schema"], custom_serializer=cv.custom_serializer
        )
    }
    assert fields[CONF_USERNAME]["secret"] is True
    assert fields[CONF_USERNAME]["required"] is True
    assert fields[CONF_PASSWORD]["secret"] is True
    assert fields[CONF_PASSWORD]["selector"]["text"]["type"] == "password"
    assert "secret" not in fields["host"]
    validated = result["data_schema"]({**ENTRY_DATA})
    assert validated[CONF_USERNAME] == ENTRY_DATA[CONF_USERNAME]
    assert validated[CONF_PASSWORD] == ENTRY_DATA[CONF_PASSWORD]


@pytest.mark.parametrize(
    ("setup", "error"),
    [
        (lambda d: setattr(d, "login_answer", err(400)), "invalid_auth"),
        (lambda d: setattr(d, "login_answer", err(403)), "two_factor"),
        (lambda d: setattr(d, "raise_error", aiohttp.ClientError()), "cannot_connect"),
        (
            lambda d: setattr(
                d,
                "raise_error",
                aiohttp.ClientConnectorCertificateError(MagicMock(), Exception("bad")),
            ),
            "ssl_error",
        ),
        (lambda d: setattr(d, "raise_error", ValueError("bug")), "unknown"),
        (
            lambda d: d.routes.__setitem__(
                ("SYNO.DSM.Info", "getinfo"), lambda _x: ok({"model": "DS923+"})
            ),
            "no_serial",
        ),
    ],
)
async def test_user_flow_errors(
    hass: HomeAssistant, fake_session: FakeSession, dsm: FakeDsm, setup: Any, error: str
) -> None:
    saved_routes = dict(dsm.routes)
    setup(dsm)
    result = await hass.config_entries.flow.async_configure(
        (await _start(hass))["flow_id"], dict(ENTRY_DATA)
    )
    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": error}

    dsm.login_answer = None
    dsm.raise_error = None
    dsm.routes = saved_routes
    result = await hass.config_entries.flow.async_configure(result["flow_id"], dict(ENTRY_DATA))
    assert result["type"] is FlowResultType.CREATE_ENTRY


async def test_user_flow_already_configured(
    hass: HomeAssistant, fake_session: FakeSession, mock_config_entry: MockConfigEntry
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.flow.async_configure(
        (await _start(hass))["flow_id"], dict(ENTRY_DATA)
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth(
    hass: HomeAssistant,
    fake_session: FakeSession,
    dsm: FakeDsm,
    mock_config_entry: MockConfigEntry,
) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await mock_config_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    dsm.login_answer = err(400)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "ha-backup", CONF_PASSWORD: "wrong"}
    )
    assert result["errors"] == {"base": "invalid_auth"}

    dsm.login_answer = None
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "ha-backup2", CONF_PASSWORD: "new-password"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_config_entry.data[CONF_PASSWORD] == "new-password"
    assert mock_config_entry.data[CONF_USERNAME] == "ha-backup2"


async def test_reauth_wrong_nas(
    hass: HomeAssistant,
    fake_session: FakeSession,
    dsm: FakeDsm,
    mock_config_entry: MockConfigEntry,
) -> None:
    mock_config_entry.add_to_hass(hass)
    dsm.routes[("SYNO.DSM.Info", "getinfo")] = lambda _d: ok({"model": "X", "serial": "OTHER"})
    result = await mock_config_entry.start_reauth_flow(hass)
    result = await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_USERNAME: "ha-backup", CONF_PASSWORD: "pw"}
    )
    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "wrong_nas"
    assert mock_config_entry.data[CONF_PASSWORD] == ENTRY_DATA[CONF_PASSWORD]


async def test_options_flow(hass: HomeAssistant, mock_config_entry: MockConfigEntry) -> None:
    mock_config_entry.add_to_hass(hass)
    result = await hass.config_entries.options.async_init(mock_config_entry.entry_id)
    assert result["type"] is FlowResultType.FORM
    result = await hass.config_entries.options.async_configure(
        result["flow_id"],
        {CONF_SCAN_INTERVAL_MINUTES: 30.0, CONF_STALE_HOURS: 50.0, CONF_SCHEDULED_TASKS: True},
    )
    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert mock_config_entry.options == {
        CONF_SCAN_INTERVAL_MINUTES: 30,
        CONF_STALE_HOURS: 50,
        CONF_SCHEDULED_TASKS: True,
    }
