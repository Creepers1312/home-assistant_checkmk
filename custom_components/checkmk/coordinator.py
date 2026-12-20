"""Data update coordinator for the Checkmk integration."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed

from .api import CheckmkApiError, CheckmkAuthError, CheckmkClient
from .const import (
    CONF_FILTER_IGNORE_CASE,
    CONF_HOST_EXCLUDE,
    CONF_HOST_INCLUDE,
    CONF_METRIC_EXCLUDE,
    CONF_METRIC_INCLUDE,
    CONF_SERVICE_EXCLUDE,
    CONF_SERVICE_INCLUDE,
    DEFAULT_FILTER_IGNORE_CASE,
)
from .parsing import NameFilter, parse_pattern_list

_LOGGER = logging.getLogger(__name__)

type CheckmkData = dict[str, dict[Any, dict[str, Any]]]


@dataclass(frozen=True)
class CheckmkFilters:
    """The host, service and metric filters of one config entry."""

    hosts: NameFilter = field(default_factory=NameFilter)
    services: NameFilter = field(default_factory=NameFilter)
    metrics: NameFilter = field(default_factory=NameFilter)

    @classmethod
    def from_options(cls, options: Mapping[str, Any]) -> CheckmkFilters:
        """Build the filters from a config entry's options."""
        ignore_case = bool(
            options.get(CONF_FILTER_IGNORE_CASE, DEFAULT_FILTER_IGNORE_CASE)
        )

        def _build(include_key: str, exclude_key: str) -> NameFilter:
            return NameFilter.from_patterns(
                parse_pattern_list(options.get(include_key)),
                parse_pattern_list(options.get(exclude_key)),
                ignore_case=ignore_case,
            )

        return cls(
            hosts=_build(CONF_HOST_INCLUDE, CONF_HOST_EXCLUDE),
            services=_build(CONF_SERVICE_INCLUDE, CONF_SERVICE_EXCLUDE),
            metrics=_build(CONF_METRIC_INCLUDE, CONF_METRIC_EXCLUDE),
        )

    def host_passes(self, host: str) -> bool:
        """Return True when ``host`` passes the host filter."""
        return self.hosts.matches(host)

    def service_passes(self, host: str, description: str) -> bool:
        """Return True when the service and its host pass the filters.

        A service is only kept when its host also passes - otherwise the
        service would show up under a non-existent host device.
        """
        return self.host_passes(host) and self.services.matches(description)

    def metric_passes(self, metric: str) -> bool:
        """Return True when the perfdata metric name passes the metric filter."""
        return self.metrics.matches(metric)

    def apply(
        self, hosts: list[dict[str, Any]], services: list[dict[str, Any]]
    ) -> CheckmkData:
        """Filter raw API results into the coordinator's data layout."""
        return {
            "hosts": {
                host["name"]: host
                for host in hosts
                if host.get("name") and self.host_passes(host["name"])
            },
            "services": {
                (service["host_name"], service["description"]): service
                for service in services
                if service.get("host_name")
                and service.get("description")
                and self.service_passes(
                    service["host_name"], service["description"]
                )
            },
        }


class CheckmkCoordinator(DataUpdateCoordinator[CheckmkData]):
    """Polls the Checkmk REST API and caches host/service state."""

    def __init__(
        self,
        hass: HomeAssistant,
        entry: ConfigEntry,
        client: CheckmkClient,
        scan_interval: int,
        *,
        filters: CheckmkFilters | None = None,
    ) -> None:
        """Initialise the coordinator."""
        super().__init__(
            hass,
            _LOGGER,
            name="Checkmk",
            config_entry=entry,
            update_interval=timedelta(seconds=scan_interval),
        )
        self.client = client
        self.filters = filters or CheckmkFilters()
        # Unfiltered result of the last poll - the options-flow preview needs
        # to evaluate *new* filters against everything Checkmk knows about.
        self.raw_hosts: list[dict[str, Any]] = []
        self.raw_services: list[dict[str, Any]] = []

    async def _async_update_data(self) -> CheckmkData:
        """Fetch the current host and service state from Checkmk."""
        try:
            hosts, services = await asyncio.gather(
                self.client.async_get_hosts(),
                self.client.async_get_services(),
            )
        except CheckmkAuthError as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except CheckmkApiError as err:
            raise UpdateFailed(str(err)) from err

        self.raw_hosts = hosts
        self.raw_services = services
        return self.filters.apply(hosts, services)
