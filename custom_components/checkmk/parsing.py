"""Pure helpers that have no Home Assistant dependencies."""

from __future__ import annotations

import re
from collections.abc import Iterable
from dataclasses import dataclass
from fnmatch import translate
from typing import Any

# Number followed by an optional unit, e.g. "0.05ms", "90%", "1024".
_PERF_VALUE = re.compile(r"^(-?[0-9]*\.?[0-9]+)\s*(.*)$")

# Six hex pairs separated by ``:`` or ``-`` and labelled ``MAC:``. Matches the
# format used by Checkmk's interface checks (``lnx_if`` uses colons,
# ``winperf_if`` historically uses hyphens).
_MAC_PATTERN = re.compile(
    r"MAC:\s*([0-9A-Fa-f]{2}(?:[:-][0-9A-Fa-f]{2}){5})"
)

# All-zero MAC sometimes reported by virtual or disabled interfaces - not a
# real identity, so it must not be used to link devices across integrations.
_PLACEHOLDER_MAC = "00:00:00:00:00:00"


@dataclass(frozen=True)
class PerfValue:
    """One parsed perfdata token: ``name=value[unit];warn;crit;min;max``."""

    value: float
    unit: str | None = None
    warn: float | None = None
    crit: float | None = None
    min: float | None = None
    max: float | None = None

    def limits(self) -> dict[str, float]:
        """Return the warn/crit/min/max fields that are set."""
        return {
            key: number
            for key in ("warn", "crit", "min", "max")
            if (number := getattr(self, key)) is not None
        }


def _perf_number(text: str) -> float | None:
    """Parse a threshold/min/max field; ranges like ``10:20`` yield ``None``.

    Only plain numbers are accepted - Nagios range syntax (``@10:20``,
    ``~:5``) has no single numeric meaning. A trailing unit is tolerated.
    """
    match = _PERF_VALUE.match(text.strip())
    if not match or ":" in match.group(2):
        return None
    return float(match.group(1))


def parse_perf_data_full(perf_data: Any) -> dict[str, PerfValue]:
    """Parse a Checkmk ``perf_data`` field into ``{metric: PerfValue}``.

    Each performance-data token has the format
    ``name=value[unit][;warn;crit;min;max]``. Tokens without a parsable value
    are silently skipped; unparsable or empty limit fields are ``None``.
    """
    result: dict[str, PerfValue] = {}
    if not perf_data:
        return result

    if isinstance(perf_data, str):
        tokens = perf_data.split()
    elif isinstance(perf_data, (list, tuple)):
        tokens = [str(token) for token in perf_data]
    else:
        return result

    for token in tokens:
        name, sep, rest = token.partition("=")
        if not sep or not name:
            continue
        fields = rest.split(";")
        match = _PERF_VALUE.match(fields[0])
        if not match:
            continue
        limits = [_perf_number(field) for field in fields[1:5]]
        limits += [None] * (4 - len(limits))
        result[name] = PerfValue(
            float(match.group(1)), match.group(2) or None, *limits
        )
    return result


def parse_perf_data(perf_data: Any) -> dict[str, tuple[float, str | None]]:
    """Parse a Checkmk ``perf_data`` field into ``{metric: (value, unit)}``."""
    return {
        name: (perf.value, perf.unit)
        for name, perf in parse_perf_data_full(perf_data).items()
    }


def is_problem(entry: dict[str, Any]) -> bool:
    """Return True if ``entry`` represents an unhandled monitoring problem.

    A "problem" is a non-OK state that has neither been acknowledged nor
    masked by a scheduled downtime.
    """
    return bool(
        entry.get("state")
        and not entry.get("acknowledged")
        and not entry.get("scheduled_downtime_depth")
    )


def parse_pattern_list(text: Any) -> list[str]:
    """Split a multi-line filter input into a list of non-empty patterns.

    Accepts the raw value from the options flow (string, list, or ``None``);
    returns trimmed entries with blanks dropped so empty lines in the textarea
    do not turn into match-everything globs.
    """
    if not text:
        return []
    if isinstance(text, (list, tuple)):
        lines = [str(item) for item in text]
    else:
        lines = str(text).splitlines()
    return [line.strip() for line in lines if line.strip()]


def extract_macs(services: Iterable[dict[str, Any]]) -> set[str]:
    """Collect interface MAC addresses from a host's service plugin outputs.

    Checkmk's interface checks embed the MAC in the plugin output, e.g.
    ``[ens34], (up), MAC: 00:0C:29:6D:C5:A9, Speed: ...``. We pull every
    occurrence out of any service belonging to one host, normalise to
    lowercase colon-separated form, and drop the all-zeros placeholder so
    virtual NICs don't accidentally link unrelated hosts together.
    """
    macs: set[str] = set()
    for service in services:
        text = service.get("plugin_output") if isinstance(service, dict) else None
        if not isinstance(text, str):
            continue
        for match in _MAC_PATTERN.finditer(text):
            mac = match.group(1).replace("-", ":").lower()
            if mac != _PLACEHOLDER_MAC:
                macs.add(mac)
    return macs


REGEX_PREFIX = "re:"


def _compile_pattern(pattern: str, ignore_case: bool) -> re.Pattern[str]:
    """Compile one filter pattern into a regex usable with ``.search``.

    ``re:``-prefixed patterns are taken verbatim (unanchored, like
    ``re.search``); everything else is a shell glob that must match the whole
    name, exactly like ``fnmatch``.
    """
    flags = re.IGNORECASE if ignore_case else 0
    if pattern.startswith(REGEX_PREFIX):
        return re.compile(pattern[len(REGEX_PREFIX) :], flags)
    return re.compile(r"\A" + translate(pattern), flags)


def invalid_patterns(patterns: Iterable[str]) -> list[str]:
    """Return the ``re:`` patterns that are not valid regular expressions."""
    invalid: list[str] = []
    for pattern in patterns:
        if not pattern.startswith(REGEX_PREFIX):
            continue
        try:
            re.compile(pattern[len(REGEX_PREFIX) :])
        except re.error:
            invalid.append(pattern)
    return invalid


@dataclass(frozen=True)
class NameFilter:
    """Include/exclude filter over names (hosts, services, metrics).

    Empty ``include`` means "match anything"; ``exclude`` always wins.
    """

    include: tuple[re.Pattern[str], ...] = ()
    exclude: tuple[re.Pattern[str], ...] = ()

    @classmethod
    def from_patterns(
        cls,
        include: Iterable[str] | None = None,
        exclude: Iterable[str] | None = None,
        *,
        ignore_case: bool = False,
    ) -> NameFilter:
        """Build a filter from raw pattern strings.

        Raises ``re.error`` for an invalid ``re:`` pattern; callers that take
        user input should run :func:`invalid_patterns` first.
        """
        return cls(
            include=tuple(_compile_pattern(p, ignore_case) for p in include or ()),
            exclude=tuple(_compile_pattern(p, ignore_case) for p in exclude or ()),
        )

    def matches(self, name: str) -> bool:
        """Return True when ``name`` passes the filter."""
        if self.include and not any(p.search(name) for p in self.include):
            return False
        return not any(p.search(name) for p in self.exclude)


def matches_filter(
    name: str,
    includes: list[str],
    excludes: list[str],
    *,
    ignore_case: bool = False,
) -> bool:
    """Decide whether ``name`` passes an include/exclude filter.

    Patterns are shell globs (``*``, ``?``, ``[abc]``) or, with a ``re:``
    prefix, regular expressions. Empty ``includes`` means "match anything";
    excludes always win over includes. Case-sensitive unless ``ignore_case``.
    """
    return NameFilter.from_patterns(
        includes, excludes, ignore_case=ignore_case
    ).matches(name)


PREVIEW_LIMIT = 20


def format_preview(
    names: Iterable[str],
    more_template: str,
    limit: int = PREVIEW_LIMIT,
) -> str:
    """Render names as a Markdown list capped at ``limit`` entries.

    ``more_template`` is a translated ``str.format`` template with an ``{n}``
    field, appended as the last line when entries were cut off. Names are
    sorted and wrapped in code spans so ``_`` or ``*`` in host and metric
    names do not turn into Markdown formatting.
    """
    ordered = sorted(names)
    lines = [f"- `{name}`" for name in ordered[:limit]]
    if len(ordered) > limit:
        lines.append(f"- {more_template.format(n=len(ordered) - limit)}")
    return "\n".join(lines) if lines else "-"
