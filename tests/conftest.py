"""Test bootstrap for the Checkmk custom component."""

from __future__ import annotations

from unittest.mock import AsyncMock, MagicMock

import pytest

pytest_plugins = ["pytest_homeassistant_custom_component"]


@pytest.fixture(autouse=True)
def auto_enable_custom_integrations(enable_custom_integrations):
    """Let Home Assistant discover ``custom_components/checkmk`` during tests.

    Without this, ``homeassistant.loader`` raises ``IntegrationNotFound`` and
    every config-flow / service test fails at startup.
    """
    yield


@pytest.fixture
def mock_client() -> MagicMock:
    """Return a ``CheckmkClient`` substitute with every method mocked."""
    client = MagicMock()
    client.async_validate = AsyncMock(return_value={})
    client.async_get_hosts = AsyncMock(return_value=[])
    client.async_get_services = AsyncMock(return_value=[])
    client.async_acknowledge_host = AsyncMock()
    client.async_acknowledge_service = AsyncMock()
    client.async_schedule_host_downtime = AsyncMock()
    client.async_schedule_service_downtime = AsyncMock()
    return client
