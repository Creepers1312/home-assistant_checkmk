"""Tests for the Checkmk data update coordinator's filter logic."""

from __future__ import annotations

from unittest.mock import AsyncMock

from homeassistant.const import (
    CONF_PASSWORD,
    CONF_URL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.checkmk.const import DOMAIN
from custom_components.checkmk.coordinator import (
    CheckmkCoordinator,
    CheckmkFilters,
)
from custom_components.checkmk.parsing import NameFilter

ENTRY_DATA = {
    CONF_URL: "https://cmk.example.com/mysite",
    CONF_USERNAME: "auto",
    CONF_PASSWORD: "secret",
    CONF_VERIFY_SSL: True,
}


def _make_hosts() -> list[dict]:
    return [
        {"name": "web-01", "state": 0},
        {"name": "web-02", "state": 1},
        {"name": "db-01", "state": 0},
        {"name": "infra-01", "state": 0},
    ]


def _make_services() -> list[dict]:
    return [
        {"host_name": "web-01", "description": "CPU load", "state": 0},
        {"host_name": "web-01", "description": "NTP Time", "state": 1},
        {"host_name": "db-01", "description": "CPU load", "state": 0},
        {"host_name": "infra-01", "description": "CPU load", "state": 0},
        # Orphan: belongs to a host the host endpoint did not return.
        {"host_name": "ghost", "description": "CPU load", "state": 0},
    ]


def _build_coordinator(
    hass: HomeAssistant,
    *,
    host_include: list[str] | None = None,
    host_exclude: list[str] | None = None,
    service_include: list[str] | None = None,
    service_exclude: list[str] | None = None,
) -> CheckmkCoordinator:
    entry = MockConfigEntry(domain=DOMAIN, data=ENTRY_DATA, options={})
    entry.add_to_hass(hass)
    client = AsyncMock()
    client.async_get_hosts = AsyncMock(return_value=_make_hosts())
    client.async_get_services = AsyncMock(return_value=_make_services())
    filters = CheckmkFilters(
        hosts=NameFilter.from_patterns(host_include, host_exclude),
        services=NameFilter.from_patterns(service_include, service_exclude),
    )
    return CheckmkCoordinator(
        hass, entry, client, scan_interval=60, filters=filters
    )


class TestCoordinatorFilters:
    async def test_unfiltered_returns_everything(self, hass: HomeAssistant) -> None:
        coordinator = _build_coordinator(hass)
        data = await coordinator._async_update_data()
        assert set(data["hosts"]) == {"web-01", "web-02", "db-01", "infra-01"}
        # The orphan service is still kept - it just won't pass any host filter.
        assert ("ghost", "CPU load") in data["services"]

    async def test_host_include_keeps_only_matches(
        self, hass: HomeAssistant
    ) -> None:
        coordinator = _build_coordinator(hass, host_include=["web-*"])
        data = await coordinator._async_update_data()
        assert set(data["hosts"]) == {"web-01", "web-02"}
        # Services on excluded hosts are dropped too - otherwise they would
        # try to attach to a non-existent host device.
        assert all(host.startswith("web-") for host, _ in data["services"])

    async def test_host_exclude_overrides_include(
        self, hass: HomeAssistant
    ) -> None:
        coordinator = _build_coordinator(
            hass, host_include=["*"], host_exclude=["infra-*"]
        )
        data = await coordinator._async_update_data()
        assert "infra-01" not in data["hosts"]
        assert ("infra-01", "CPU load") not in data["services"]

    async def test_service_exclude_drops_matching_descriptions(
        self, hass: HomeAssistant
    ) -> None:
        coordinator = _build_coordinator(hass, service_exclude=["NTP*"])
        data = await coordinator._async_update_data()
        # All hosts remain, only the NTP service is gone.
        assert "web-01" in data["hosts"]
        assert ("web-01", "NTP Time") not in data["services"]
        assert ("web-01", "CPU load") in data["services"]

    async def test_service_include_keeps_only_matches(
        self, hass: HomeAssistant
    ) -> None:
        coordinator = _build_coordinator(hass, service_include=["CPU *"])
        data = await coordinator._async_update_data()
        descriptions = {desc for _, desc in data["services"]}
        assert descriptions == {"CPU load"}

    async def test_raw_results_are_kept_unfiltered(
        self, hass: HomeAssistant
    ) -> None:
        coordinator = _build_coordinator(hass, host_include=["web-*"])
        await coordinator._async_update_data()
        assert len(coordinator.raw_hosts) == 4
        assert len(coordinator.raw_services) == 5


class TestFiltersFromOptions:
    def test_empty_options_pass_everything(self) -> None:
        filters = CheckmkFilters.from_options({})
        assert filters.host_passes("any")
        assert filters.service_passes("any", "thing")
        assert filters.metric_passes("util")

    def test_regex_and_ignore_case_options(self) -> None:
        filters = CheckmkFilters.from_options(
            {
                "host_include": "re:^web-\\d+$",
                "service_exclude": "ntp*",
                "metric_include": "fs_used*\nre:^if_.*_out$",
                "metric_exclude": "fs_used_percent",
                "filter_ignore_case": True,
            }
        )
        assert filters.host_passes("WEB-01")
        assert not filters.host_passes("web-xx")
        assert not filters.service_passes("web-01", "NTP Time")
        assert filters.service_passes("web-01", "CPU load")
        # Host filter still applies to services.
        assert not filters.service_passes("db-01", "CPU load")
        assert filters.metric_passes("fs_used")
        assert filters.metric_passes("if_eth0_out")
        assert not filters.metric_passes("fs_used_percent")
        assert not filters.metric_passes("util")

    def test_case_sensitive_by_default(self) -> None:
        filters = CheckmkFilters.from_options({"host_include": "web-*"})
        assert not filters.host_passes("WEB-01")
