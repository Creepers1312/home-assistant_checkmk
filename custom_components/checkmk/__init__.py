"""The Checkmk integration."""

from __future__ import annotations

import logging
from typing import Any

from homeassistant.config_entries import ConfigEntry
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_URL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
    Platform,
)
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from . import unique_ids
from .api import CheckmkClient
from .cleanup import async_cleanup_registry
from .const import (
    CONF_CREATE_METRIC_SENSORS,
    CONF_FILTER_IGNORE_CASE,
    DEFAULT_CREATE_METRIC_SENSORS,
    DEFAULT_FILTER_IGNORE_CASE,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    PATTERN_OPTIONS,
)
from .coordinator import CheckmkCoordinator, CheckmkFilters
from .parsing import REGEX_PREFIX, extract_macs, parse_pattern_list
from .services import async_register_services

_LOGGER = logging.getLogger(__name__)

PLATFORMS: list[Platform] = [Platform.BINARY_SENSOR, Platform.SENSOR]

type CheckmkConfigEntry = ConfigEntry[CheckmkCoordinator]


async def async_setup_entry(hass: HomeAssistant, entry: CheckmkConfigEntry) -> bool:
    """Set up Checkmk from a config entry."""
    verify_ssl = entry.data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
    session = async_get_clientsession(hass, verify_ssl=verify_ssl)

    client = CheckmkClient(
        session,
        entry.data[CONF_URL],
        entry.data[CONF_USERNAME],
        entry.data[CONF_PASSWORD],
    )

    scan_interval = entry.options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL)
    coordinator = CheckmkCoordinator(
        hass,
        entry,
        client,
        scan_interval,
        filters=CheckmkFilters.from_options(entry.options),
    )
    await coordinator.async_config_entry_first_refresh()

    entry.runtime_data = coordinator
    async_cleanup_registry(
        hass,
        entry,
        coordinator.data,
        create_metrics=entry.options.get(
            CONF_CREATE_METRIC_SENSORS, DEFAULT_CREATE_METRIC_SENSORS
        ),
        filters=coordinator.filters,
    )
    _async_register_devices(hass, entry, coordinator.data)

    @callback
    def _sync_devices() -> None:
        _async_register_devices(hass, entry, coordinator.data)

    entry.async_on_unload(coordinator.async_add_listener(_sync_devices))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    entry.async_on_unload(entry.add_update_listener(_async_reload_entry))
    async_register_services(hass)
    return True


@callback
def _async_register_devices(
    hass: HomeAssistant,
    entry: CheckmkConfigEntry,
    data: dict[str, Any] | None,
) -> None:
    """Register the hub + host devices with their MAC connections.

    Running this on every coordinator update keeps device entries in sync
    with the MACs we can pull out of interface plugin outputs. The lookups
    are in-memory and idempotent, so re-running is cheap.
    """
    device_registry = dr.async_get(hass)

    # Hub device upfront so per-host devices always have a resolvable parent
    # even if a platform hasn't registered yet.
    device_registry.async_get_or_create(
        config_entry_id=entry.entry_id,
        identifiers={(DOMAIN, unique_ids.hub_device(entry.entry_id))},
        name=f"Checkmk ({entry.title})",
        manufacturer="Checkmk",
        entry_type=dr.DeviceEntryType.SERVICE,
        configuration_url=entry.data.get(CONF_URL),
    )

    if not data:
        return

    services_by_host: dict[str, list[dict[str, Any]]] = {}
    for (host, _desc), service in data.get("services", {}).items():
        services_by_host.setdefault(host, []).append(service)

    host_names = set(data.get("hosts", {})) | set(services_by_host)
    for host in host_names:
        macs = extract_macs(services_by_host.get(host, []))
        if not macs:
            continue
        device_registry.async_get_or_create(
            config_entry_id=entry.entry_id,
            identifiers={(DOMAIN, unique_ids.host_device(entry.entry_id, host))},
            connections={(dr.CONNECTION_NETWORK_MAC, mac) for mac in macs},
            name=host,
            manufacturer="Checkmk",
            model="Monitored host",
            via_device=(DOMAIN, entry.entry_id),
        )


async def async_unload_entry(hass: HomeAssistant, entry: CheckmkConfigEntry) -> bool:
    """Unload a config entry."""
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_migrate_entry(hass: HomeAssistant, entry: CheckmkConfigEntry) -> bool:
    """Migrate an old config entry to the current schema."""
    if entry.version > 1:
        # Downgrade from a future major version - we cannot read that.
        return False

    if entry.version == 1 and entry.minor_version < 2:
        # 1.2 introduced ``re:`` regex patterns. A pre-existing glob that
        # happened to start with ``re:`` is rewritten to ``[r]e:`` - the
        # identical glob - so its meaning does not silently change.
        options = dict(entry.options)
        for key in PATTERN_OPTIONS:
            patterns = parse_pattern_list(options.get(key))
            if any(p.startswith(REGEX_PREFIX) for p in patterns):
                options[key] = "\n".join(
                    f"[r]{p[1:]}" if p.startswith(REGEX_PREFIX) else p
                    for p in patterns
                )
        options.setdefault(CONF_FILTER_IGNORE_CASE, DEFAULT_FILTER_IGNORE_CASE)
        hass.config_entries.async_update_entry(
            entry, options=options, version=1, minor_version=2
        )
        _LOGGER.debug("Migrated Checkmk config entry to version 1.2")

    return True


async def _async_reload_entry(hass: HomeAssistant, entry: CheckmkConfigEntry) -> None:
    """Reload the entry when its options change."""
    await hass.config_entries.async_reload(entry.entry_id)
