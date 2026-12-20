"""Sensor platform for the Checkmk integration."""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from typing import Any

from homeassistant.components.sensor import (
    UNIT_CONVERTERS,
    SensorDeviceClass,
    SensorEntity,
    SensorEntityDescription,
    SensorStateClass,
)
from homeassistant.const import CONF_URL
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.entity_platform import AddEntitiesCallback
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import CheckmkConfigEntry
from .const import (
    CONF_CREATE_METRIC_SENSORS,
    DEFAULT_CREATE_METRIC_SENSORS,
    DOMAIN,
    HOST_STATE,
    SERVICE_STATE,
)
from . import unique_ids
from .coordinator import CheckmkCoordinator
from .metrics import METRIC_SPECS, MetricSpec, spec_for, visibility_for
from .parsing import PerfValue, parse_perf_data, parse_perf_data_full

@dataclass(frozen=True, kw_only=True)
class CheckmkSummaryDescription(SensorEntityDescription):
    """Describes a Checkmk site-wide summary sensor."""

    value_fn: Callable[[dict[str, Any]], int]


def _count(items: dict, state: int) -> int:
    """Count entries in ``items`` whose Livestatus ``state`` matches."""
    return sum(1 for entry in items.values() if entry.get("state") == state)


def _problems(data: dict[str, Any]) -> int:
    """Count unhandled problems (no ack, not in a scheduled downtime)."""
    total = 0
    for entry in (*data["hosts"].values(), *data["services"].values()):
        if (
            entry.get("state")
            and not entry.get("acknowledged")
            and not entry.get("scheduled_downtime_depth")
        ):
            total += 1
    return total


SUMMARY_SENSORS: tuple[CheckmkSummaryDescription, ...] = (
    CheckmkSummaryDescription(
        key="hosts_total",
        name="Hosts total",
        icon="mdi:server",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d["hosts"]),
    ),
    CheckmkSummaryDescription(
        key="hosts_down",
        name="Hosts down",
        icon="mdi:server-off",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _count(d["hosts"], 1),
    ),
    CheckmkSummaryDescription(
        key="hosts_unreachable",
        name="Hosts unreachable",
        icon="mdi:server-network-off",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _count(d["hosts"], 2),
    ),
    CheckmkSummaryDescription(
        key="services_total",
        name="Services total",
        icon="mdi:cog",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: len(d["services"]),
    ),
    CheckmkSummaryDescription(
        key="services_warning",
        name="Services warning",
        icon="mdi:alert",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _count(d["services"], 1),
    ),
    CheckmkSummaryDescription(
        key="services_critical",
        name="Services critical",
        icon="mdi:alert-circle",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _count(d["services"], 2),
    ),
    CheckmkSummaryDescription(
        key="services_unknown",
        name="Services unknown",
        icon="mdi:help-circle",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=lambda d: _count(d["services"], 3),
    ),
    CheckmkSummaryDescription(
        key="problems",
        name="Open problems",
        icon="mdi:alert-decagram",
        state_class=SensorStateClass.MEASUREMENT,
        value_fn=_problems,
    ),
)


async def async_setup_entry(
    hass: HomeAssistant,
    entry: CheckmkConfigEntry,
    async_add_entities: AddEntitiesCallback,
) -> None:
    """Set up the Checkmk sensors and keep them in sync with discovery."""
    coordinator = entry.runtime_data
    create_metrics = entry.options.get(
        CONF_CREATE_METRIC_SENSORS, DEFAULT_CREATE_METRIC_SENSORS
    )

    async_add_entities(
        CheckmkSummarySensor(coordinator, entry, description)
        for description in SUMMARY_SENSORS
    )

    known_hosts: set[str] = set()
    known_services: set[tuple[str, str]] = set()
    known_metrics: set[tuple[str, str, str]] = set()

    @callback
    def _discover() -> None:
        """Add entities for hosts/services/metrics that appeared in Checkmk."""
        data = coordinator.data or {"hosts": {}, "services": {}}
        new_entities: list[SensorEntity] = []

        # Ensure every host referenced by a service has a host sensor, even if
        # Checkmk reported the service before the host (or the host endpoint
        # filtered it out). This guarantees ``via_device`` always resolves.
        host_names = set(data["hosts"]) | {
            host for host, _ in data["services"]
        }

        for host in host_names:
            if host not in known_hosts:
                known_hosts.add(host)
                new_entities.append(CheckmkHostSensor(coordinator, entry, host))

        for key, service in data["services"].items():
            if key not in known_services:
                known_services.add(key)
                new_entities.append(CheckmkServiceSensor(coordinator, entry, key))

            if create_metrics:
                for metric in parse_perf_data(service.get("perf_data")):
                    if not coordinator.filters.metric_passes(metric):
                        continue
                    metric_key = (*key, metric)
                    if metric_key not in known_metrics:
                        known_metrics.add(metric_key)
                        new_entities.append(
                            CheckmkMetricSensor(coordinator, entry, key, metric)
                        )

        if new_entities:
            async_add_entities(new_entities)

    _discover()
    entry.async_on_unload(coordinator.async_add_listener(_discover))


class CheckmkBaseEntity(CoordinatorEntity[CheckmkCoordinator]):
    """Common base for all Checkmk entities."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: CheckmkCoordinator, entry: CheckmkConfigEntry) -> None:
        """Initialise the entity."""
        super().__init__(coordinator)
        self._entry = entry

    @property
    def _hub_device(self) -> DeviceInfo:
        """Return the device info for the Checkmk site itself."""
        return DeviceInfo(
            identifiers={(DOMAIN, unique_ids.hub_device(self._entry.entry_id))},
            name=f"Checkmk ({self._entry.title})",
            manufacturer="Checkmk",
            entry_type="service",
            configuration_url=self._entry.data.get(CONF_URL),
        )

    def _host_device(self, host: str) -> DeviceInfo:
        """Return the device info for a monitored host."""
        return DeviceInfo(
            identifiers={(DOMAIN, unique_ids.host_device(self._entry.entry_id, host))},
            name=host,
            manufacturer="Checkmk",
            model="Monitored host",
            via_device=(DOMAIN, self._entry.entry_id),
        )


class CheckmkSummarySensor(CheckmkBaseEntity, SensorEntity):
    """A site-wide summary sensor (counts of hosts/services/problems)."""

    entity_description: CheckmkSummaryDescription

    def __init__(
        self,
        coordinator: CheckmkCoordinator,
        entry: CheckmkConfigEntry,
        description: CheckmkSummaryDescription,
    ) -> None:
        """Initialise the summary sensor."""
        super().__init__(coordinator, entry)
        self.entity_description = description
        self._attr_unique_id = unique_ids.summary(entry.entry_id, description.key)
        self._attr_device_info = self._hub_device

    @property
    def native_value(self) -> int | None:
        """Return the computed summary value."""
        if not self.coordinator.data:
            return None
        return self.entity_description.value_fn(self.coordinator.data)


class CheckmkHostSensor(CheckmkBaseEntity, SensorEntity):
    """Reports the monitoring state of a single host."""

    _attr_name = "Status"
    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(HOST_STATE.values())
    _attr_icon = "mdi:server"

    def __init__(
        self, coordinator: CheckmkCoordinator, entry: CheckmkConfigEntry, host: str
    ) -> None:
        """Initialise the host sensor."""
        super().__init__(coordinator, entry)
        self._host = host
        self._attr_unique_id = unique_ids.host_status(entry.entry_id, host)
        self._attr_device_info = self._host_device(host)

    @property
    def _data(self) -> dict[str, Any] | None:
        """Return the raw Checkmk record for this host."""
        return (self.coordinator.data or {}).get("hosts", {}).get(self._host)

    @property
    def available(self) -> bool:
        """Return whether the host is still known to Checkmk."""
        return super().available and self._data is not None

    @property
    def native_value(self) -> str | None:
        """Return the host state as a readable string."""
        if not (data := self._data):
            return None
        return HOST_STATE.get(data.get("state"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra detail about the host."""
        data = self._data or {}
        return _common_attributes(data) | {"address": data.get("address")}


class CheckmkServiceSensor(CheckmkBaseEntity, SensorEntity):
    """Reports the monitoring state of a single service."""

    _attr_device_class = SensorDeviceClass.ENUM
    _attr_options = list(SERVICE_STATE.values())
    _attr_icon = "mdi:cog"

    def __init__(
        self,
        coordinator: CheckmkCoordinator,
        entry: CheckmkConfigEntry,
        key: tuple[str, str],
    ) -> None:
        """Initialise the service sensor."""
        super().__init__(coordinator, entry)
        self._key = key
        host, description = key
        self._host = host
        self._attr_name = description
        self._attr_unique_id = unique_ids.service_status(
            entry.entry_id, host, description
        )
        self._attr_device_info = self._host_device(host)

    @property
    def _data(self) -> dict[str, Any] | None:
        """Return the raw Checkmk record for this service."""
        return (self.coordinator.data or {}).get("services", {}).get(self._key)

    @property
    def available(self) -> bool:
        """Return whether the service is still known to Checkmk."""
        return super().available and self._data is not None

    @property
    def native_value(self) -> str | None:
        """Return the service state as a readable string."""
        if not (data := self._data):
            return None
        return SERVICE_STATE.get(data.get("state"))

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return extra detail about the service."""
        return _common_attributes(self._data or {})


class CheckmkMetricSensor(CheckmkBaseEntity, SensorEntity):
    """Reports a single numeric performance metric of a service."""

    def __init__(
        self,
        coordinator: CheckmkCoordinator,
        entry: CheckmkConfigEntry,
        key: tuple[str, str],
        metric: str,
    ) -> None:
        """Initialise the metric sensor."""
        super().__init__(coordinator, entry)
        self._key = key
        self._metric = metric
        host, description = key
        self._attr_name = f"{description} {metric}"
        self._attr_unique_id = unique_ids.metric(
            entry.entry_id, host, description, metric
        )
        self._attr_device_info = self._host_device(host)

        # Catalog metadata is known before the first value arrives; metrics
        # outside the catalog fall back to their perfdata unit suffix.
        self._catalog_spec = METRIC_SPECS.get(metric)

        # Three-tier visibility: most metrics land in the "Diagnostic"
        # section, only a small whitelist of dashboard-worthy metrics goes to
        # the main sensor area. Unknown metrics default to "diagnostic
        # hidden" so the dashboard stays sane no matter what plugin Checkmk
        # ships next.
        category, enabled_default = visibility_for(metric)
        self._attr_entity_category = category
        self._attr_entity_registry_enabled_default = enabled_default

    @property
    def _perf(self) -> PerfValue | None:
        """Return the parsed perfdata entry for this metric."""
        service = (self.coordinator.data or {}).get("services", {}).get(self._key)
        if not service:
            return None
        return parse_perf_data_full(service.get("perf_data")).get(self._metric)

    @property
    def available(self) -> bool:
        """Return whether the metric is still present."""
        return super().available and self._perf is not None

    @property
    def native_value(self) -> float | None:
        """Return the numeric metric value."""
        perf = self._perf
        return perf.value if perf else None

    def _spec(self) -> MetricSpec | None:
        """Return the catalog spec, or the one implied by the unit suffix."""
        if self._catalog_spec is not None:
            return self._catalog_spec
        perf = self._perf
        return spec_for(self._metric, perf.unit if perf else None)

    @property
    def device_class(self) -> SensorDeviceClass | None:
        """Return the device class from the catalog or the unit suffix."""
        spec = self._spec()
        return spec.device_class if spec else None

    @property
    def state_class(self) -> SensorStateClass | None:
        """Return the state class; numeric metrics default to measurement."""
        spec = self._spec()
        return spec.state_class if spec else SensorStateClass.MEASUREMENT

    @property
    def native_unit_of_measurement(self) -> str | None:
        """Return the unit for this metric.

        Order: catalog entry -> known perfdata suffix -> raw suffix -> None.
        """
        if (spec := self._spec()) is not None and spec.unit is not None:
            return spec.unit
        perf = self._perf
        return perf.unit if perf and perf.unit else None

    @property
    def extra_state_attributes(self) -> dict[str, float] | None:
        """Expose the perfdata warn/crit/min/max limits that are present.

        Values are converted to the unit the state is displayed in, so an
        automation can compare ``state`` and ``crit`` directly even when the
        user picked a different display unit.
        """
        perf = self._perf
        if not perf or not (limits := perf.limits()):
            return None
        convert = self._limit_converter()
        return {key: convert(number) for key, number in limits.items()}

    def _limit_converter(self) -> Callable[[float], float]:
        """Return a converter from the native to the displayed unit."""
        native = self.native_unit_of_measurement
        display = self.unit_of_measurement
        converter = UNIT_CONVERTERS.get(self.device_class)
        if (
            converter is None
            or native == display
            or native not in converter.VALID_UNITS
            or display not in converter.VALID_UNITS
        ):
            return lambda number: number
        return converter.converter_factory(native, display)


def _common_attributes(data: dict[str, Any]) -> dict[str, Any]:
    """Return state attributes shared by host and service sensors."""
    last_check = data.get("last_check")
    return {
        "plugin_output": data.get("plugin_output"),
        "acknowledged": bool(data.get("acknowledged")),
        "in_downtime": bool(data.get("scheduled_downtime_depth")),
        "last_check": (
            dt_util.utc_from_timestamp(last_check).isoformat()
            if last_check
            else None
        ),
    }
