"""Tests for config entry setup and migration."""

from __future__ import annotations

from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_URL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.checkmk.const import DOMAIN
from custom_components.checkmk.diagnostics import (
    async_get_config_entry_diagnostics,
)

ENTRY_DATA = {
    CONF_URL: "https://cmk.example.com/mysite",
    CONF_USERNAME: "auto",
    CONF_PASSWORD: "secret",
    CONF_VERIFY_SSL: True,
}


class TestMigration:
    async def test_v1_1_is_migrated_to_v1_2(
        self, hass: HomeAssistant, mock_client
    ) -> None:
        entry = MockConfigEntry(
            domain=DOMAIN,
            data=ENTRY_DATA,
            version=1,
            minor_version=1,
            options={
                "host_include": "web-*\nre:legacy*",
                "service_exclude": "NTP*",
            },
        )
        entry.add_to_hass(hass)

        with patch(
            "custom_components.checkmk.CheckmkClient", return_value=mock_client
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        assert entry.state is ConfigEntryState.LOADED
        assert entry.version == 1
        assert entry.minor_version == 2
        # Legacy glob starting with ``re:`` keeps its glob meaning.
        assert entry.options["host_include"] == "web-*\n[r]e:legacy*"
        assert entry.options["service_exclude"] == "NTP*"
        assert entry.options["filter_ignore_case"] is False

    async def test_future_major_version_is_refused(
        self, hass: HomeAssistant, mock_client
    ) -> None:
        entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, version=2)
        entry.add_to_hass(hass)

        with patch(
            "custom_components.checkmk.CheckmkClient", return_value=mock_client
        ):
            assert not await hass.config_entries.async_setup(entry.entry_id)

        assert entry.state is ConfigEntryState.MIGRATION_ERROR


class TestExistingFeaturesStillWork:
    """Regression guard for features that predate the 0.6.0 changes."""

    async def _setup(self, hass: HomeAssistant, mock_client) -> MockConfigEntry:
        mock_client.async_get_hosts.return_value = [
            {"name": "nas", "state": 0},
            {"name": "web-01", "state": 1},
        ]
        mock_client.async_get_services.return_value = [
            {
                "host_name": "nas",
                "description": "Interface eth0",
                "state": 0,
                "plugin_output": "[eth0], (up), MAC: AA:BB:CC:00:11:22, Speed: 1 GBit/s",
                "perf_data": "in=100 out=200",
            },
            {
                "host_name": "web-01",
                "description": "CPU load",
                "state": 2,
                "plugin_output": "CRIT",
                "perf_data": "load1=9",
            },
        ]
        entry = MockConfigEntry(
            domain=DOMAIN, data=ENTRY_DATA, version=1, minor_version=2
        )
        entry.add_to_hass(hass)
        with patch(
            "custom_components.checkmk.CheckmkClient", return_value=mock_client
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()
        return entry

    async def test_mac_device_linking(self, hass: HomeAssistant, mock_client) -> None:
        entry = await self._setup(hass, mock_client)
        device = dr.async_get(hass).async_get_device(
            identifiers={(DOMAIN, f"{entry.entry_id}_nas")}
        )
        assert (dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:00:11:22") in device.connections

    async def test_site_aggregates(self, hass: HomeAssistant, mock_client) -> None:
        entry = await self._setup(hass, mock_client)
        registry = er.async_get(hass)

        def state(platform: str, suffix: str) -> str:
            entity_id = registry.async_get_entity_id(
                platform, DOMAIN, f"{entry.entry_id}_{suffix}"
            )
            return hass.states.get(entity_id).state

        assert state("sensor", "hosts_total") == "2"
        assert state("sensor", "hosts_down") == "1"
        assert state("sensor", "services_critical") == "1"
        assert state("sensor", "problems") == "2"
        assert state("binary_sensor", "has_problems") == "on"
        assert state("binary_sensor", "host_problem_web-01") == "on"

    async def test_diagnostics_redacts_secret(
        self, hass: HomeAssistant, mock_client
    ) -> None:
        entry = await self._setup(hass, mock_client)
        diag = await async_get_config_entry_diagnostics(hass, entry)
        assert diag["entry"]["data"][CONF_PASSWORD] == "**REDACTED**"
        assert diag["host_count"] == 2
        assert diag["service_count"] == 2

    async def test_unload(self, hass: HomeAssistant, mock_client) -> None:
        entry = await self._setup(hass, mock_client)
        assert await hass.config_entries.async_unload(entry.entry_id)
        assert entry.state is ConfigEntryState.NOT_LOADED
        # Services stay registered across unload (see CLAUDE.md).
        assert hass.services.has_service(DOMAIN, "acknowledge")
