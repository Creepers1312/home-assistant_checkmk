"""Entity-level tests for the Checkmk sensor platform."""

from __future__ import annotations

from unittest.mock import MagicMock, patch

import pytest
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_URL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er
from homeassistant.util.unit_system import US_CUSTOMARY_SYSTEM
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.checkmk.const import DOMAIN

ENTRY_DATA = {
    CONF_URL: "https://cmk.example.com/mysite",
    CONF_USERNAME: "auto",
    CONF_PASSWORD: "secret",
    CONF_VERIFY_SSL: True,
}

HOSTS = [{"name": "web-01", "state": 0}]
SERVICES = [
    {
        "host_name": "web-01",
        "description": "Filesystem /",
        "state": 1,
        "plugin_output": "WARN - 85% used",
        "last_check": 1_700_000_000,
        "perf_data": "fs_used_percent=85;80;90;0;100 fs_used=8500;;;0",
    },
    {
        "host_name": "web-01",
        "description": "CPU utilization",
        "state": 0,
        "plugin_output": "OK",
        "last_check": 1_700_000_000,
        "perf_data": "util=12.5",
    },
    {
        "host_name": "web-01",
        "description": "Temperature",
        "state": 0,
        "plugin_output": "OK - 40 °C",
        "last_check": 1_700_000_000,
        "perf_data": "temp=40;60;80",
    },
]


async def _setup(
    hass: HomeAssistant,
    mock_client: MagicMock,
    options: dict | None = None,
    *,
    enable: tuple[str, ...] = (),
) -> MockConfigEntry:
    mock_client.async_get_hosts.return_value = HOSTS
    mock_client.async_get_services.return_value = SERVICES
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=ENTRY_DATA,
        options=options or {},
        version=1,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    # Hidden-tier metrics are disabled by default; pre-registering them
    # without ``disabled_by`` lets a test read their state.
    registry = er.async_get(hass)
    for suffix in enable:
        registry.async_get_or_create(
            "sensor", DOMAIN, f"{entry.entry_id}_{suffix}", config_entry=entry
        )
    with patch(
        "custom_components.checkmk.CheckmkClient", return_value=mock_client
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
    return entry


def _entity_id(hass: HomeAssistant, entry: MockConfigEntry, suffix: str) -> str:
    entity_id = er.async_get(hass).async_get_entity_id(
        "sensor", DOMAIN, f"{entry.entry_id}_{suffix}"
    )
    assert entity_id, suffix
    return entity_id


class TestThresholdAttributes:
    async def test_limits_are_exposed_as_numbers(
        self, hass: HomeAssistant, mock_client: MagicMock
    ) -> None:
        entry = await _setup(hass, mock_client)
        state = hass.states.get(
            _entity_id(hass, entry, "metric_web_01_filesystem_fs_used_percent")
        )
        assert state.state == "85.0"
        assert state.attributes["warn"] == 80.0
        assert state.attributes["crit"] == 90.0
        assert state.attributes["min"] == 0.0
        assert state.attributes["max"] == 100.0

    async def test_only_present_limits_are_exposed(
        self, hass: HomeAssistant, mock_client: MagicMock
    ) -> None:
        entry = await _setup(hass, mock_client)
        state = hass.states.get(
            _entity_id(hass, entry, "metric_web_01_filesystem_fs_used")
        )
        assert state.attributes["min"] == 0.0
        for key in ("warn", "crit", "max"):
            assert key not in state.attributes

    async def test_no_limits_no_attributes(
        self, hass: HomeAssistant, mock_client: MagicMock
    ) -> None:
        entry = await _setup(hass, mock_client)
        state = hass.states.get(
            _entity_id(hass, entry, "metric_web_01_cpu_utilization_util")
        )
        for key in ("warn", "crit", "min", "max"):
            assert key not in state.attributes

    async def test_limits_follow_display_unit(
        self, hass: HomeAssistant, mock_client: MagicMock
    ) -> None:
        hass.config.units = US_CUSTOMARY_SYSTEM
        entry = await _setup(
            hass, mock_client, enable=("metric_web_01_temperature_temp",)
        )
        state = hass.states.get(
            _entity_id(hass, entry, "metric_web_01_temperature_temp")
        )
        assert state.attributes["unit_of_measurement"] == "°F"
        assert float(state.state) == pytest.approx(104.0)
        assert state.attributes["warn"] == pytest.approx(140.0)
        assert state.attributes["crit"] == pytest.approx(176.0)


class TestServiceSensorAttributes:
    async def test_plugin_output_and_last_check(
        self, hass: HomeAssistant, mock_client: MagicMock
    ) -> None:
        entry = await _setup(hass, mock_client)
        state = hass.states.get(
            _entity_id(hass, entry, "service_web_01_filesystem")
        )
        assert state.state == "warning"
        assert state.attributes["plugin_output"] == "WARN - 85% used"
        assert state.attributes["last_check"] == "2023-11-14T22:13:20+00:00"


class TestMetricFilter:
    async def test_metric_filter_limits_created_sensors(
        self, hass: HomeAssistant, mock_client: MagicMock
    ) -> None:
        entry = await _setup(
            hass,
            mock_client,
            {"metric_include": "fs_*\nre:^te", "metric_exclude": "fs_used"},
        )
        registry = er.async_get(hass)
        unique_ids = {
            e.unique_id
            for e in er.async_entries_for_config_entry(registry, entry.entry_id)
        }
        prefix = f"{entry.entry_id}_metric_web_01_"
        metric_ids = {u.removeprefix(prefix) for u in unique_ids if u.startswith(prefix)}
        assert metric_ids == {"filesystem_fs_used_percent", "temperature_temp"}


class TestUnitFallback:
    async def test_unknown_metric_uses_perfdata_suffix(
        self, hass: HomeAssistant, mock_client: MagicMock
    ) -> None:
        SERVICES_WITH_SUFFIX = [
            {
                "host_name": "web-01",
                "description": "PING",
                "state": 0,
                "perf_data": "rta=0.5ms;200ms;500ms;0 pl=0%;80;100 raw=7furlongs",
            }
        ]
        mock_client.async_get_services.return_value = SERVICES_WITH_SUFFIX
        entry = MockConfigEntry(
            domain=DOMAIN, data=ENTRY_DATA, version=1, minor_version=2
        )
        entry.add_to_hass(hass)
        registry = er.async_get(hass)
        for metric in ("rta", "pl", "raw"):
            registry.async_get_or_create(
                "sensor",
                DOMAIN,
                f"{entry.entry_id}_metric_web_01_ping_{metric}",
                config_entry=entry,
            )
        mock_client.async_get_hosts.return_value = HOSTS
        with patch(
            "custom_components.checkmk.CheckmkClient", return_value=mock_client
        ):
            assert await hass.config_entries.async_setup(entry.entry_id)
            await hass.async_block_till_done()

        rta = hass.states.get(_entity_id(hass, entry, "metric_web_01_ping_rta"))
        assert rta.attributes["device_class"] == "duration"
        assert rta.attributes["state_class"] == "measurement"
        assert rta.attributes["crit"] == 500.0
        pl = hass.states.get(_entity_id(hass, entry, "metric_web_01_ping_pl"))
        assert pl.attributes["unit_of_measurement"] == "%"
        raw = hass.states.get(_entity_id(hass, entry, "metric_web_01_ping_raw"))
        assert raw.attributes["unit_of_measurement"] == "furlongs"
        assert "device_class" not in raw.attributes
        assert raw.attributes["state_class"] == "measurement"
