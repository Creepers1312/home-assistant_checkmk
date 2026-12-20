"""Config flow tests for the Checkmk integration."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant import config_entries
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_URL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.checkmk.api import (
    CheckmkAuthError,
    CheckmkConnectionError,
)
from custom_components.checkmk.const import DOMAIN

VALID_INPUT = {
    CONF_URL: "https://cmk.example.com/mysite",
    CONF_USERNAME: "auto",
    CONF_PASSWORD: "secret",
    CONF_VERIFY_SSL: True,
}


def _patch_validate(side_effect=None, return_value=None):
    """Patch ``CheckmkClient.async_validate`` for the duration of a test."""
    return patch(
        "custom_components.checkmk.config_flow.CheckmkClient.async_validate",
        new=AsyncMock(side_effect=side_effect, return_value=return_value),
    )


class TestUserFlow:
    async def test_happy_path_creates_entry(self, hass: HomeAssistant) -> None:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {}

        with _patch_validate(return_value={}):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], VALID_INPUT
            )

        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert result["title"] == VALID_INPUT[CONF_URL]
        assert result["data"][CONF_URL] == VALID_INPUT[CONF_URL]
        assert result["data"][CONF_USERNAME] == "auto"
        assert result["data"][CONF_PASSWORD] == "secret"

    async def test_trailing_slash_is_stripped(self, hass: HomeAssistant) -> None:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        with _patch_validate(return_value={}):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {**VALID_INPUT, CONF_URL: VALID_INPUT[CONF_URL] + "/"},
            )

        assert result["type"] == FlowResultType.CREATE_ENTRY
        # The stored URL must not keep the trailing slash; otherwise the API
        # base URL would double up its own slash and break requests.
        assert result["data"][CONF_URL] == VALID_INPUT[CONF_URL]

    @pytest.mark.parametrize(
        ("side_effect", "expected"),
        [
            (CheckmkAuthError("bad creds"), "invalid_auth"),
            (CheckmkConnectionError("nope"), "cannot_connect"),
            (RuntimeError("boom"), "unknown"),
        ],
    )
    async def test_validation_errors_are_surfaced(
        self, hass: HomeAssistant, side_effect: Exception, expected: str
    ) -> None:
        result = await hass.config_entries.flow.async_init(
            DOMAIN, context={"source": config_entries.SOURCE_USER}
        )
        with _patch_validate(side_effect=side_effect):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], VALID_INPUT
            )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {"base": expected}

    async def test_duplicate_site_is_aborted(self, hass: HomeAssistant) -> None:
        MockConfigEntry(
            domain=DOMAIN,
            unique_id=VALID_INPUT[CONF_URL].lower(),
            data=VALID_INPUT,
        ).add_to_hass(hass)

        result = await hass.config_entries.flow.async_init(
            DOMAIN,
            context={"source": config_entries.SOURCE_USER},
            data=VALID_INPUT,
        )
        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "already_configured"


class TestReauthFlow:
    async def test_reauth_updates_entry_on_success(
        self, hass: HomeAssistant
    ) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=VALID_INPUT[CONF_URL].lower(),
            data=VALID_INPUT,
        )
        entry.add_to_hass(hass)

        result = await entry.start_reauth_flow(hass)
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "reauth_confirm"

        with _patch_validate(return_value={}):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_USERNAME: "auto", CONF_PASSWORD: "fresh"},
            )

        assert result["type"] == FlowResultType.ABORT
        assert result["reason"] == "reauth_successful"
        assert entry.data[CONF_PASSWORD] == "fresh"

    async def test_reauth_shows_error_on_invalid_credentials(
        self, hass: HomeAssistant
    ) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            unique_id=VALID_INPUT[CONF_URL].lower(),
            data=VALID_INPUT,
        )
        entry.add_to_hass(hass)

        result = await entry.start_reauth_flow(hass)
        with _patch_validate(side_effect=CheckmkAuthError("bad")):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"],
                {CONF_USERNAME: "auto", CONF_PASSWORD: "wrong"},
            )

        assert result["type"] == FlowResultType.FORM
        assert result["errors"] == {"base": "invalid_auth"}
        # Entry must not be updated until the new credentials validate.
        assert entry.data[CONF_PASSWORD] == "secret"


def _options_entry(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        unique_id=VALID_INPUT[CONF_URL].lower(),
        data=VALID_INPUT,
        options=options or {},
        version=1,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    return entry


@pytest.fixture
def preview_client(mock_client):
    """Mock client with enough hosts to exercise the 20-entry preview cap."""
    mock_client.async_get_hosts.return_value = [
        {"name": f"web-{i:02d}", "state": 0} for i in range(25)
    ] + [{"name": "db-01", "state": 0}]
    mock_client.async_get_services.return_value = [
        {
            "host_name": "db-01",
            "description": "Filesystem /",
            "state": 0,
            "perf_data": "fs_used=1;;;0 fs_used_percent=2 fs_size=3",
        },
        {
            "host_name": "web-00",
            "description": "Interface eth0",
            "state": 0,
            "perf_data": "in=1 out=2",
        },
        {
            "host_name": "web-00",
            "description": "NTP Time",
            "state": 0,
            "perf_data": "offset=0.1",
        },
    ]
    with patch(
        "custom_components.checkmk.CheckmkClient", return_value=mock_client
    ):
        yield mock_client


class TestOptionsFlow:
    async def test_four_step_round_trip(self, hass: HomeAssistant) -> None:
        entry = _options_entry(hass)

        result = await hass.config_entries.options.async_init(entry.entry_id)
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "init"

        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {
                "scan_interval": 120,
                "create_metric_sensors": True,
                "filter_ignore_case": True,
            },
        )
        assert result["step_id"] == "hosts"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {"host_include": "web-*\ndb-*", "host_exclude": ""},
        )
        assert result["step_id"] == "services"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {"service_include": "", "service_exclude": "NTP*\nCheck_MK Discovery"},
        )
        assert result["step_id"] == "metrics"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {"metric_include": "re:^fs_", "metric_exclude": "fs_size"},
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert entry.options == {
            "scan_interval": 120,
            "create_metric_sensors": True,
            "filter_ignore_case": True,
            "host_include": "web-*\ndb-*",
            "host_exclude": "",
            "service_include": "",
            "service_exclude": "NTP*\nCheck_MK Discovery",
            "metric_include": "re:^fs_",
            "metric_exclude": "fs_size",
        }

    async def test_metrics_step_skipped_without_metric_sensors(
        self, hass: HomeAssistant
    ) -> None:
        entry = _options_entry(hass, {"metric_include": "keep-me"})
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {"scan_interval": 60, "create_metric_sensors": False},
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        assert entry.options["create_metric_sensors"] is False
        # Untouched metric filter is preserved for when sensors come back.
        assert entry.options["metric_include"] == "keep-me"

    async def test_invalid_regex_is_rejected(self, hass: HomeAssistant) -> None:
        entry = _options_entry(hass)
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {"host_include": "web-*\nre:([a-", "host_exclude": "re:ok"},
        )
        assert result["type"] == FlowResultType.FORM
        assert result["step_id"] == "hosts"
        assert result["errors"] == {"host_include": "invalid_regex"}
        assert result["description_placeholders"]["invalid_pattern"] == "re:([a-"

        # Fixing the pattern lets the flow continue.
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"host_include": "re:^web-"}
        )
        assert result["step_id"] == "services"

    async def test_invalid_metric_regex_is_rejected(
        self, hass: HomeAssistant
    ) -> None:
        entry = _options_entry(hass)
        result = await hass.config_entries.options.async_init(entry.entry_id)
        for _ in range(3):
            result = await hass.config_entries.options.async_configure(
                result["flow_id"], {}
            )
        assert result["step_id"] == "metrics"
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"metric_exclude": "re:*bad"}
        )
        assert result["errors"] == {"metric_exclude": "invalid_regex"}
        assert entry.options == {}

    async def test_preview_without_loaded_entry(self, hass: HomeAssistant) -> None:
        entry = _options_entry(hass)
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {}
        )
        assert result["description_placeholders"]["count"] == "0"
        assert result["description_placeholders"]["total"] == "0"
        assert result["description_placeholders"]["preview"] == "-"


class TestOptionsPreview:
    async def _loaded(self, hass: HomeAssistant) -> MockConfigEntry:
        entry = _options_entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        return entry

    async def test_host_preview_is_capped_at_twenty(
        self, hass: HomeAssistant, preview_client
    ) -> None:
        entry = await self._loaded(hass)
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {}
        )
        assert result["step_id"] == "hosts"
        placeholders = result["description_placeholders"]
        assert placeholders["count"] == "26"
        assert placeholders["total"] == "26"
        lines = placeholders["preview"].splitlines()
        assert len(lines) == 21
        assert lines[0] == "- `db-01`"
        assert lines[-1] == "- … and 6 more"

    async def test_refresh_preview_shows_new_patterns(
        self, hass: HomeAssistant, preview_client
    ) -> None:
        entry = await self._loaded(hass)
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"filter_ignore_case": True}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"],
            {"host_include": "DB-*", "refresh_preview": True},
        )
        # Same step again, preview reflects the typed (case-insensitive) glob.
        assert result["step_id"] == "hosts"
        assert result["description_placeholders"]["count"] == "1"
        assert result["description_placeholders"]["preview"] == "- `db-01`"

    async def test_service_and_metric_preview_follow_upstream_filters(
        self, hass: HomeAssistant, preview_client
    ) -> None:
        entry = await self._loaded(hass)
        result = await hass.config_entries.options.async_init(entry.entry_id)
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {}
        )
        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"host_exclude": "db-*"}
        )
        assert result["step_id"] == "services"
        placeholders = result["description_placeholders"]
        assert placeholders["total"] == "3"
        assert placeholders["preview"] == (
            "- `web-00: Interface eth0`\n- `web-00: NTP Time`"
        )

        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"service_exclude": "NTP*"}
        )
        assert result["step_id"] == "metrics"
        placeholders = result["description_placeholders"]
        assert placeholders["count"] == "2"
        assert placeholders["preview"] == "- `in`\n- `out`"

        result = await hass.config_entries.options.async_configure(
            result["flow_id"], {"metric_exclude": "out"}
        )
        assert result["type"] == FlowResultType.CREATE_ENTRY
        await hass.async_block_till_done()
        # Options changed -> update listener reloaded the entry.
        assert entry.state is config_entries.ConfigEntryState.LOADED
        assert entry.runtime_data.filters.metric_passes("out") is False
