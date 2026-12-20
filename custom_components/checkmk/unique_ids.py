"""Single source of truth for entity unique_ids and device identifiers.

The formats are frozen: changing one orphans every existing entity of that
kind. ``tests/test_cleanup.py`` pins them.
"""

from __future__ import annotations

from homeassistant.util import slugify


def summary(entry_id: str, key: str) -> str:
    """Return the unique_id of a site-wide summary sensor."""
    return f"{entry_id}_{key}"


def site_problem(entry_id: str) -> str:
    """Return the unique_id of the site-wide problem binary sensor."""
    return f"{entry_id}_has_problems"


def host_status(entry_id: str, host: str) -> str:
    """Return the unique_id of a host status sensor."""
    return f"{entry_id}_host_{host}"


def host_problem(entry_id: str, host: str) -> str:
    """Return the unique_id of a host problem binary sensor."""
    return f"{entry_id}_host_problem_{host}"


def service_status(entry_id: str, host: str, description: str) -> str:
    """Return the unique_id of a service status sensor."""
    return f"{entry_id}_service_{slugify(host)}_{slugify(description)}"


def metric_prefix(entry_id: str, host: str, description: str) -> str:
    """Return the unique_id prefix shared by all metrics of one service."""
    return f"{entry_id}_metric_{slugify(host)}_{slugify(description)}_"


def metric(entry_id: str, host: str, description: str, name: str) -> str:
    """Return the unique_id of a perfdata metric sensor."""
    return f"{metric_prefix(entry_id, host, description)}{slugify(name)}"


def hub_device(entry_id: str) -> str:
    """Return the device identifier value of the Checkmk site hub."""
    return entry_id


def host_device(entry_id: str, host: str) -> str:
    """Return the device identifier value of a monitored host."""
    return f"{entry_id}_{host}"
