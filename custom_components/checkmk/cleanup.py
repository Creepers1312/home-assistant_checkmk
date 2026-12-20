"""Remove registry entries that the current data and filters no longer produce."""

from __future__ import annotations

import logging
from collections.abc import Iterable
from dataclasses import dataclass, field

from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr, entity_registry as er

from . import unique_ids
from .const import DOMAIN
from .coordinator import CheckmkData, CheckmkFilters
from .parsing import parse_perf_data

_LOGGER = logging.getLogger(__name__)


@dataclass
class ExpectedRegistry:
    """What the integration would create for the current data."""

    unique_ids: set[str] = field(default_factory=set)
    # Metric unique_id prefixes of services that currently report no
    # perfdata at all (UNKNOWN/PENDING). Their metric sensors are kept: an
    # outage must not wipe the user's customisations.
    keep_prefixes: set[str] = field(default_factory=set)
    device_identifiers: set[str] = field(default_factory=set)

    def keeps(self, unique_id: str) -> bool:
        """Return True when an entity with ``unique_id`` should stay."""
        return unique_id in self.unique_ids or any(
            unique_id.startswith(prefix) for prefix in self.keep_prefixes
        )


def expected_registry(
    entry_id: str,
    data: CheckmkData,
    *,
    summary_keys: Iterable[str],
    create_metrics: bool,
    filters: CheckmkFilters,
) -> ExpectedRegistry:
    """Compute the unique_ids and devices the platforms would set up.

    Mirrors the discovery callbacks of ``sensor`` and ``binary_sensor``: the
    host set includes hosts only referenced by services (orphans).
    """
    expected = ExpectedRegistry()
    ids = expected.unique_ids
    ids.update(unique_ids.summary(entry_id, key) for key in summary_keys)
    ids.add(unique_ids.site_problem(entry_id))
    expected.device_identifiers.add(unique_ids.hub_device(entry_id))

    hosts = set(data["hosts"]) | {host for host, _ in data["services"]}
    for host in hosts:
        ids.add(unique_ids.host_status(entry_id, host))
        ids.add(unique_ids.host_problem(entry_id, host))
        expected.device_identifiers.add(unique_ids.host_device(entry_id, host))

    for (host, description), service in data["services"].items():
        ids.add(unique_ids.service_status(entry_id, host, description))
        if not create_metrics:
            continue
        metrics = parse_perf_data(service.get("perf_data"))
        if not metrics:
            expected.keep_prefixes.add(
                unique_ids.metric_prefix(entry_id, host, description)
            )
            continue
        ids.update(
            unique_ids.metric(entry_id, host, description, name)
            for name in metrics
            if filters.metric_passes(name)
        )
    return expected


@callback
def async_cleanup_registry(
    hass: HomeAssistant,
    entry: ConfigEntry,
    data: CheckmkData | None,
    *,
    create_metrics: bool,
    filters: CheckmkFilters,
) -> tuple[int, int]:
    """Drop stale entities and devices of ``entry``; return how many.

    Runs once per setup (HA start, reload, options change), never on a
    regular poll. An empty result from Checkmk is treated as a glitch and
    removes nothing.
    """
    if not data or (not data["hosts"] and not data["services"]):
        return (0, 0)

    # Imported here: ``sensor`` imports the package ``__init__``, which
    # imports this module.
    from .sensor import SUMMARY_SENSORS  # noqa: PLC0415

    expected = expected_registry(
        entry.entry_id,
        data,
        summary_keys=[description.key for description in SUMMARY_SENSORS],
        create_metrics=create_metrics,
        filters=filters,
    )

    entity_registry = er.async_get(hass)
    removed_entities = 0
    for entity in er.async_entries_for_config_entry(
        entity_registry, entry.entry_id
    ):
        if entity.platform == DOMAIN and not expected.keeps(entity.unique_id):
            entity_registry.async_remove(entity.entity_id)
            removed_entities += 1

    device_registry = dr.async_get(hass)
    removed_devices = 0
    for device in dr.async_entries_for_config_entry(
        device_registry, entry.entry_id
    ):
        ours = {value for domain, value in device.identifiers if domain == DOMAIN}
        if ours & expected.device_identifiers:
            continue
        # Detach only this config entry: a host device merged via MAC with
        # another integration survives for that integration.
        device_registry.async_update_device(
            device.id, remove_config_entry_id=entry.entry_id
        )
        removed_devices += 1

    if removed_entities or removed_devices:
        _LOGGER.info(
            "Removed %d stale entities and %d stale devices of %s",
            removed_entities,
            removed_devices,
            entry.title,
        )
    return (removed_entities, removed_devices)
