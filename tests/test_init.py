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
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.checkmk.const import DOMAIN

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
