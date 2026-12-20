"""Config and options flow for the Checkmk integration."""

from __future__ import annotations

import logging
from collections.abc import Awaitable, Callable, Mapping
from typing import Any

import voluptuous as vol
from homeassistant.config_entries import (
    ConfigFlow,
    ConfigFlowResult,
    OptionsFlow,
)
from homeassistant.const import (
    CONF_PASSWORD,
    CONF_SCAN_INTERVAL,
    CONF_URL,
    CONF_USERNAME,
    CONF_VERIFY_SSL,
)
from homeassistant.core import callback
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.selector import (
    TextSelector,
    TextSelectorConfig,
)

from .api import CheckmkAuthError, CheckmkClient, CheckmkConnectionError
from .const import (
    CONF_CREATE_METRIC_SENSORS,
    CONF_FILTER_IGNORE_CASE,
    CONF_HOST_EXCLUDE,
    CONF_HOST_INCLUDE,
    CONF_METRIC_EXCLUDE,
    CONF_METRIC_INCLUDE,
    CONF_SERVICE_EXCLUDE,
    CONF_SERVICE_INCLUDE,
    DEFAULT_CREATE_METRIC_SENSORS,
    DEFAULT_FILTER_IGNORE_CASE,
    DEFAULT_PATTERN_LIST,
    DEFAULT_SCAN_INTERVAL,
    DEFAULT_VERIFY_SSL,
    DOMAIN,
    MIN_SCAN_INTERVAL,
    PATTERN_OPTIONS,
)
from .coordinator import CheckmkFilters
from .parsing import (
    format_preview,
    invalid_patterns,
    parse_pattern_list,
    parse_perf_data,
)

_PATTERN_SELECTOR = TextSelector(TextSelectorConfig(multiline=True))

# Flow-only checkbox: re-render the step with a preview of the patterns just
# typed instead of moving on. Never stored in the options.
CONF_REFRESH_PREVIEW = "refresh_preview"

# Last line of a truncated preview. Kept here rather than in strings.json
# because hassfest only allows known keys inside an options step.
_PREVIEW_MORE: dict[str, str] = {
    "de": "… und {n} weitere",
    "en": "… and {n} more",
}

_LOGGER = logging.getLogger(__name__)

STEP_USER_SCHEMA = vol.Schema(
    {
        vol.Required(CONF_URL): str,
        vol.Required(CONF_USERNAME): str,
        vol.Required(CONF_PASSWORD): str,
        vol.Optional(CONF_VERIFY_SSL, default=DEFAULT_VERIFY_SSL): bool,
    }
)


def _validate_patterns(
    user_input: Mapping[str, Any],
) -> tuple[dict[str, str], dict[str, str]]:
    """Reject invalid ``re:`` patterns in the filter fields of ``user_input``.

    Returns ``(errors, description_placeholders)``; the placeholder names the
    first offending pattern so the error message can quote it.
    """
    errors: dict[str, str] = {}
    bad: list[str] = []
    for key in PATTERN_OPTIONS:
        if key not in user_input:
            continue
        if invalid := invalid_patterns(parse_pattern_list(user_input[key])):
            errors[key] = "invalid_regex"
            bad.extend(invalid)
    return errors, {"invalid_pattern": bad[0] if bad else ""}


async def _validate_input(hass, data: Mapping[str, Any]) -> None:
    """Validate that the credentials can talk to Checkmk."""
    session = async_get_clientsession(
        hass, verify_ssl=data.get(CONF_VERIFY_SSL, DEFAULT_VERIFY_SSL)
    )
    client = CheckmkClient(
        session,
        data[CONF_URL],
        data[CONF_USERNAME],
        data[CONF_PASSWORD],
    )
    await client.async_validate()


class CheckmkConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle the UI configuration flow for Checkmk."""

    VERSION = 1
    MINOR_VERSION = 2

    async def async_step_user(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Handle the initial setup step."""
        errors: dict[str, str] = {}

        if user_input is not None:
            url = user_input[CONF_URL].rstrip("/")
            await self.async_set_unique_id(url.lower())
            self._abort_if_unique_id_configured()

            errors = await self._try_connect(user_input)
            if not errors:
                return self.async_create_entry(
                    title=url, data={**user_input, CONF_URL: url}
                )

        return self.async_show_form(
            step_id="user", data_schema=STEP_USER_SCHEMA, errors=errors
        )

    async def async_step_reauth(
        self, entry_data: Mapping[str, Any]
    ) -> ConfigFlowResult:
        """Start the re-authentication flow."""
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Confirm new credentials for an existing entry."""
        errors: dict[str, str] = {}
        entry = self._get_reauth_entry()

        if user_input is not None:
            merged = {**entry.data, **user_input}
            errors = await self._try_connect(merged)
            if not errors:
                return self.async_update_reload_and_abort(entry, data=merged)

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema(
                {
                    vol.Required(CONF_USERNAME): str,
                    vol.Required(CONF_PASSWORD): str,
                }
            ),
            errors=errors,
        )

    async def _try_connect(self, data: Mapping[str, Any]) -> dict[str, str]:
        """Attempt a connection and return a mapping of errors."""
        try:
            await _validate_input(self.hass, data)
        except CheckmkAuthError:
            return {"base": "invalid_auth"}
        except CheckmkConnectionError:
            return {"base": "cannot_connect"}
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error validating Checkmk connection")
            return {"base": "unknown"}
        return {}

    @staticmethod
    @callback
    def async_get_options_flow(config_entry) -> OptionsFlow:
        """Return the options flow handler."""
        return CheckmkOptionsFlow()


class CheckmkOptionsFlow(OptionsFlow):
    """Multi-step options flow: general -> hosts -> services -> metrics.

    Each filter step shows a live preview, computed from the unfiltered data
    of the coordinator's last poll, of what would pass the filters.
    """

    def __init__(self) -> None:
        """Initialise the flow state."""
        self._options: dict[str, Any] = {}

    async def async_step_init(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """General settings."""
        if not self._options:
            self._options = dict(self.config_entry.options)
        if user_input is not None:
            self._options.update(user_input)
            return await self.async_step_hosts()

        options = self._options
        schema = vol.Schema(
            {
                vol.Optional(
                    CONF_SCAN_INTERVAL,
                    default=options.get(CONF_SCAN_INTERVAL, DEFAULT_SCAN_INTERVAL),
                ): vol.All(vol.Coerce(int), vol.Clamp(min=MIN_SCAN_INTERVAL)),
                vol.Optional(
                    CONF_CREATE_METRIC_SENSORS,
                    default=options.get(
                        CONF_CREATE_METRIC_SENSORS, DEFAULT_CREATE_METRIC_SENSORS
                    ),
                ): bool,
                vol.Optional(
                    CONF_FILTER_IGNORE_CASE,
                    default=options.get(
                        CONF_FILTER_IGNORE_CASE, DEFAULT_FILTER_IGNORE_CASE
                    ),
                ): bool,
            }
        )
        return self.async_show_form(step_id="init", data_schema=schema)

    async def async_step_hosts(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Host filters with preview."""
        return await self._filter_step(
            "hosts",
            (CONF_HOST_INCLUDE, CONF_HOST_EXCLUDE),
            user_input,
            self._preview_hosts,
            self.async_step_services,
        )

    async def async_step_services(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Service filters with preview."""
        return await self._filter_step(
            "services",
            (CONF_SERVICE_INCLUDE, CONF_SERVICE_EXCLUDE),
            user_input,
            self._preview_services,
            self.async_step_metrics,
        )

    async def async_step_metrics(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Metric filters with preview; skipped when metric sensors are off."""
        if not self._options.get(
            CONF_CREATE_METRIC_SENSORS, DEFAULT_CREATE_METRIC_SENSORS
        ):
            return await self._async_finish()
        return await self._filter_step(
            "metrics",
            (CONF_METRIC_INCLUDE, CONF_METRIC_EXCLUDE),
            user_input,
            self._preview_metrics,
            self._async_finish,
        )

    async def _async_finish(
        self, user_input: dict[str, Any] | None = None
    ) -> ConfigFlowResult:
        """Store the options; the entry's update listener reloads it."""
        return self.async_create_entry(data=self._options)

    async def _filter_step(
        self,
        step_id: str,
        keys: tuple[str, str],
        user_input: dict[str, Any] | None,
        preview: Callable[[CheckmkFilters], tuple[list[str], int]],
        next_step: Callable[[], Awaitable[ConfigFlowResult]],
    ) -> ConfigFlowResult:
        """Shared form handling for the hosts/services/metrics steps."""
        errors: dict[str, str] = {}
        placeholders: dict[str, str] = {"invalid_pattern": ""}
        if user_input is not None:
            refresh = user_input.pop(CONF_REFRESH_PREVIEW, False)
            errors, placeholders = _validate_patterns(user_input)
            if not errors:
                self._options.update(user_input)
                if not refresh:
                    return await next_step()
            # Keep invalid input in the form so the user can fix it.
            values = {**self._options, **user_input}
        else:
            values = self._options

        if not errors:
            matched, total = preview(CheckmkFilters.from_options(values))
            placeholders.update(self._preview_placeholders(matched, total))
        else:
            placeholders.update(self._preview_placeholders(None, 0))

        schema = vol.Schema(
            {
                **{
                    vol.Optional(
                        key, default=values.get(key, DEFAULT_PATTERN_LIST)
                    ): _PATTERN_SELECTOR
                    for key in keys
                },
                vol.Optional(CONF_REFRESH_PREVIEW, default=False): bool,
            }
        )
        return self.async_show_form(
            step_id=step_id,
            data_schema=schema,
            errors=errors,
            description_placeholders=placeholders,
        )

    def _preview_placeholders(
        self, matched: list[str] | None, total: int
    ) -> dict[str, str]:
        language = (self.hass.config.language or "en").split("-")[0]
        more = _PREVIEW_MORE.get(language, _PREVIEW_MORE["en"])
        items = matched or []
        return {
            "count": str(len(items)),
            "total": str(total),
            "preview": format_preview(items, more),
        }

    def _raw_data(self) -> tuple[list[dict[str, Any]], list[dict[str, Any]]]:
        """Return the coordinator's unfiltered data, empty if not loaded."""
        coordinator = getattr(self.config_entry, "runtime_data", None)
        if coordinator is None:
            return [], []
        return (
            getattr(coordinator, "raw_hosts", []),
            getattr(coordinator, "raw_services", []),
        )

    def _preview_hosts(self, filters: CheckmkFilters) -> tuple[list[str], int]:
        hosts, services = self._raw_data()
        names = {h["name"] for h in hosts if h.get("name")} | {
            s["host_name"] for s in services if s.get("host_name")
        }
        return [n for n in names if filters.host_passes(n)], len(names)

    def _preview_services(self, filters: CheckmkFilters) -> tuple[list[str], int]:
        _, services = self._raw_data()
        keys = {
            (s["host_name"], s["description"])
            for s in services
            if s.get("host_name") and s.get("description")
        }
        matched = [
            f"{host}: {desc}"
            for host, desc in keys
            if filters.service_passes(host, desc)
        ]
        return matched, len(keys)

    def _preview_metrics(self, filters: CheckmkFilters) -> tuple[list[str], int]:
        """Distinct metric names of the services that pass the filters.

        ``total`` counts the distinct names before the metric filter, so the
        user sees how much the metric filter removes.
        """
        _, services = self._raw_data()
        names: set[str] = set()
        for service in services:
            host, desc = service.get("host_name"), service.get("description")
            if host and desc and filters.service_passes(host, desc):
                names.update(parse_perf_data(service.get("perf_data")))
        return [n for n in names if filters.metric_passes(n)], len(names)
