"""Tests for removing stale entities and devices on setup/reload."""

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
from homeassistant.helpers import device_registry as dr, entity_registry as er
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.checkmk import unique_ids
from custom_components.checkmk.cleanup import expected_registry
from custom_components.checkmk.const import DOMAIN
from custom_components.checkmk.coordinator import CheckmkFilters

ENTRY_DATA = {
    CONF_URL: "https://cmk.example.com/mysite",
    CONF_USERNAME: "auto",
    CONF_PASSWORD: "secret",
    CONF_VERIFY_SSL: True,
}

HOSTS = [{"name": "web-01", "state": 0}, {"name": "db-01", "state": 0}]
SERVICES = [
    {
        "host_name": "web-01",
        "description": "CPU utilization",
        "state": 0,
        "perf_data": "util=10 user=5",
    },
    {
        "host_name": "db-01",
        "description": "Filesystem /",
        "state": 0,
        "perf_data": "fs_used=1",
    },
]


class TestUniqueIdFormatsAreFrozen:
    """Changing any of these orphans existing users' entities."""

    def test_formats(self) -> None:
        assert unique_ids.summary("E", "hosts_total") == "E_hosts_total"
        assert unique_ids.site_problem("E") == "E_has_problems"
        assert unique_ids.host_status("E", "Web.01") == "E_host_Web.01"
        assert unique_ids.host_problem("E", "Web.01") == "E_host_problem_Web.01"
        assert (
            unique_ids.service_status("E", "web-01", "Filesystem /var")
            == "E_service_web_01_filesystem_var"
        )
        assert (
            unique_ids.metric("E", "web-01", "Filesystem /var", "fs_used")
            == "E_metric_web_01_filesystem_var_fs_used"
        )
        assert unique_ids.hub_device("E") == "E"
        assert unique_ids.host_device("E", "web-01") == "E_web-01"


class TestExpectedRegistry:
    def _data(self, services: list[dict]) -> dict:
        return CheckmkFilters().apply(HOSTS, services)

    def test_includes_all_entity_kinds(self) -> None:
        expected = expected_registry(
            "E",
            self._data(SERVICES),
            summary_keys=["hosts_total"],
            create_metrics=True,
            filters=CheckmkFilters(),
        )
        assert {
            "E_hosts_total",
            "E_has_problems",
            "E_host_web-01",
            "E_host_problem_db-01",
            "E_service_web_01_cpu_utilization",
            "E_metric_web_01_cpu_utilization_util",
            "E_metric_db_01_filesystem_fs_used",
        } <= expected.unique_ids
        assert expected.device_identifiers == {"E", "E_web-01", "E_db-01"}

    def test_metric_filter_and_toggle(self) -> None:
        filters = CheckmkFilters.from_options({"metric_exclude": "user"})
        expected = expected_registry(
            "E",
            self._data(SERVICES),
            summary_keys=[],
            create_metrics=True,
            filters=filters,
        )
        assert "E_metric_web_01_cpu_utilization_user" not in expected.unique_ids
        assert "E_metric_web_01_cpu_utilization_util" in expected.unique_ids

        expected = expected_registry(
            "E",
            self._data(SERVICES),
            summary_keys=[],
            create_metrics=False,
            filters=CheckmkFilters(),
        )
        assert not any("_metric_" in u for u in expected.unique_ids)

    def test_service_without_perfdata_keeps_its_metrics(self) -> None:
        services = [{**SERVICES[0], "state": 3, "perf_data": ""}]
        expected = expected_registry(
            "E",
            self._data(services),
            summary_keys=[],
            create_metrics=True,
            filters=CheckmkFilters(),
        )
        assert expected.keeps("E_metric_web_01_cpu_utilization_util")
        assert not expected.keeps("E_metric_db_01_filesystem_fs_used")

    def test_orphan_service_host_is_expected(self) -> None:
        services = [{**SERVICES[0], "host_name": "ghost"}]
        expected = expected_registry(
            "E",
            self._data(services),
            summary_keys=[],
            create_metrics=False,
            filters=CheckmkFilters(),
        )
        assert "E_host_ghost" in expected.unique_ids
        assert "E_ghost" in expected.device_identifiers


@pytest.fixture
def client(mock_client: MagicMock):
    mock_client.async_get_hosts.return_value = HOSTS
    mock_client.async_get_services.return_value = SERVICES
    with patch(
        "custom_components.checkmk.CheckmkClient", return_value=mock_client
    ):
        yield mock_client


def _entry(hass: HomeAssistant, options: dict | None = None) -> MockConfigEntry:
    entry = MockConfigEntry(
        domain=DOMAIN,
        data=ENTRY_DATA,
        options=options or {},
        version=1,
        minor_version=2,
    )
    entry.add_to_hass(hass)
    return entry


def _ours(hass: HomeAssistant, entry: MockConfigEntry) -> set[str]:
    return {
        e.unique_id
        for e in er.async_entries_for_config_entry(er.async_get(hass), entry.entry_id)
    }


class TestCleanupOnSetup:
    async def test_stale_entities_and_devices_are_removed(
        self, hass: HomeAssistant, client: MagicMock
    ) -> None:
        entry = _entry(hass)
        ent_reg = er.async_get(hass)
        dev_reg = dr.async_get(hass)

        # A host that vanished from Checkmk, with its device.
        gone_device = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{entry.entry_id}_gone-01")},
        )
        ent_reg.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{entry.entry_id}_host_gone-01",
            config_entry=entry,
            device_id=gone_device.id,
        )
        # Legacy per-service problem binary sensor (removed in 0.4.0).
        ent_reg.async_get_or_create(
            "binary_sensor",
            DOMAIN,
            f"{entry.entry_id}_service_problem_web_01_cpu_utilization",
            config_entry=entry,
        )
        # A metric that Checkmk no longer reports.
        ent_reg.async_get_or_create(
            "sensor",
            DOMAIN,
            f"{entry.entry_id}_metric_web_01_cpu_utilization_steal",
            config_entry=entry,
        )
        # A vanished host whose device was merged (via MAC) with another
        # integration's device.
        other = MockConfigEntry(domain="fritz")
        other.add_to_hass(hass)
        shared = dev_reg.async_get_or_create(
            config_entry_id=other.entry_id,
            connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:ff")},
        )
        shared = dev_reg.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, f"{entry.entry_id}_old-nas")},
            connections={(dr.CONNECTION_NETWORK_MAC, "aa:bb:cc:dd:ee:ff")},
        )

        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()

        ids = _ours(hass, entry)
        assert f"{entry.entry_id}_host_gone-01" not in ids
        assert (
            f"{entry.entry_id}_service_problem_web_01_cpu_utilization" not in ids
        )
        assert f"{entry.entry_id}_metric_web_01_cpu_utilization_steal" not in ids
        assert f"{entry.entry_id}_metric_web_01_cpu_utilization_util" in ids
        assert f"{entry.entry_id}_host_web-01" in ids

        assert dev_reg.async_get(gone_device.id) is None
        shared = dev_reg.async_get(shared.id)
        assert shared is not None
        assert shared.config_entries == {other.entry_id}

        # Live devices survive.
        assert dev_reg.async_get_device(
            identifiers={(DOMAIN, f"{entry.entry_id}_web-01")}
        )
        assert dev_reg.async_get_device(identifiers={(DOMAIN, entry.entry_id)})

    async def test_filter_change_removes_entities_on_reload(
        self, hass: HomeAssistant, client: MagicMock
    ) -> None:
        entry = _entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert f"{entry.entry_id}_host_db-01" in _ours(hass, entry)
        assert f"{entry.entry_id}_metric_web_01_cpu_utilization_user" in _ours(
            hass, entry
        )

        hass.config_entries.async_update_entry(
            entry,
            options={"host_exclude": "db-*", "metric_exclude": "user"},
        )
        await hass.async_block_till_done()

        ids = _ours(hass, entry)
        assert f"{entry.entry_id}_host_db-01" not in ids
        assert f"{entry.entry_id}_host_problem_db-01" not in ids
        assert f"{entry.entry_id}_service_db_01_filesystem" not in ids
        assert f"{entry.entry_id}_metric_db_01_filesystem_fs_used" not in ids
        assert f"{entry.entry_id}_metric_web_01_cpu_utilization_user" not in ids
        assert f"{entry.entry_id}_metric_web_01_cpu_utilization_util" in ids
        assert (
            dr.async_get(hass).async_get_device(
                identifiers={(DOMAIN, f"{entry.entry_id}_db-01")}
            )
            is None
        )

    async def test_disabling_metric_sensors_removes_them(
        self, hass: HomeAssistant, client: MagicMock
    ) -> None:
        entry = _entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        hass.config_entries.async_update_entry(
            entry, options={"create_metric_sensors": False}
        )
        await hass.async_block_till_done()
        assert not any("_metric_" in u for u in _ours(hass, entry))

    async def test_empty_checkmk_response_removes_nothing(
        self, hass: HomeAssistant, client: MagicMock
    ) -> None:
        entry = _entry(hass)
        stale = f"{entry.entry_id}_host_gone-01"
        er.async_get(hass).async_get_or_create(
            "sensor", DOMAIN, stale, config_entry=entry
        )
        client.async_get_hosts.return_value = []
        client.async_get_services.return_value = []

        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert stale in _ours(hass, entry)

    async def test_unknown_service_keeps_metric_sensors(
        self, hass: HomeAssistant, client: MagicMock
    ) -> None:
        entry = _entry(hass)
        kept = f"{entry.entry_id}_metric_web_01_cpu_utilization_util"
        er.async_get(hass).async_get_or_create(
            "sensor", DOMAIN, kept, config_entry=entry
        )
        client.async_get_services.return_value = [
            {**SERVICES[0], "state": 3, "perf_data": ""},
            SERVICES[1],
        ]

        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert kept in _ours(hass, entry)

    async def test_existing_unique_ids_are_unchanged(
        self, hass: HomeAssistant, client: MagicMock
    ) -> None:
        entry = _entry(hass)
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        eid = entry.entry_id
        assert {
            f"{eid}_hosts_total",
            f"{eid}_problems",
            f"{eid}_has_problems",
            f"{eid}_host_web-01",
            f"{eid}_host_problem_web-01",
            f"{eid}_service_web_01_cpu_utilization",
            f"{eid}_metric_web_01_cpu_utilization_util",
        } <= _ours(hass, entry)
