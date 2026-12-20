# Changelog

All notable changes to this project are documented here. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the
project uses [Semantic Versioning](https://semver.org/).

The release workflow copies the section of the tagged version into the
GitHub release notes, so keep the `## [X.Y.Z] - YYYY-MM-DD` headings.

## [Unreleased]

## [0.6.0-rc.1] - 2026-12-20

### Added
- Filter patterns prefixed with `re:` are regular expressions; plain
  patterns stay shell globs.
- Option to ignore upper/lower case in all filters (off by default).
- Separate include/exclude filter for perfdata metric names.
- Invalid regular expressions are rejected in the options flow with an
  error that quotes the pattern.
- Metric sensors expose the perfdata `warn`, `crit`, `min` and `max`
  values as attributes, converted to the displayed unit.
- Metric catalog: `power` / `power_w` (W), `humidity`, `voltage`,
  `current`, `frequency`. Metrics outside the catalog derive unit and
  device class from their perfdata suffix (`%`, `s`, `ms`, `us`, `B`,
  `KB`…`TB`, `W`, `°C`).
- Release workflow: pushing a `vX.Y.Z` tag creates the GitHub release
  after checking the tag against `manifest.json`.
- HACS default-store checklist in the README.

### Changed
- The options flow is a four-step assistant (general, hosts, services,
  metrics). Each filter step previews what currently passes (max. 20
  entries plus "… and N more").
- **Entities and devices that no longer pass the filters, or that
  Checkmk no longer reports, are removed from the registry when the
  integration is set up** (start, reload, options change) instead of
  staying "unavailable". Nothing is removed when Checkmk returns no data
  at all, and services without perfdata keep their metric sensors.
  Devices merged with other integrations are only detached.
- Leftover per-service problem binary sensors from before 0.4.0 are
  removed automatically.
- Config entry version 1.2. The migration keeps legacy globs that
  start with `re:` working as globs (rewritten to `[r]e:`).

## [0.5.0-rc.1] - 2026-05-25

### Added
- Host devices are linked to the same physical device of other
  integrations through MAC addresses parsed from interface checks.

## [0.4.0] - 2026-05-24

Promotes 0.4.0-rc.2 unchanged.

## [0.4.0-rc.2] - 2026-05-24

### Changed
- Trimmed the diagnostic-visible metric tier.
- README rewritten in English for the new entity model.

## [0.4.0-rc.1] - 2026-05-24

### Changed
- **Breaking:** one entity per Checkmk service (enum status sensor).
  The per-service problem binary sensors were removed.

## [0.3.0] - 2026-05-24

### Added
- Host and service include/exclude glob filters in the options flow.

## [0.2.5] - 2026-05-23

### Changed
- Brand assets duplicated into the integration root.

## [0.2.4] - 2026-05-23

### Added
- Three-tier visibility policy for metric sensors.

## [0.2.3] - 2026-05-23

### Added
- Perfdata metric names are mapped to Home Assistant units and device
  classes (`METRIC_SPECS`).

### Removed
- `reschedule_check` service - the Checkmk REST API does not offer it.

## [0.2.2] - 2026-05-23

### Fixed
- hassfest, HACS and test failures in CI.

## [0.2.1] - 2026-05-23

### Added
- Initial public version: config flow, host/service/summary sensors,
  binary sensors, `checkmk.acknowledge` and `checkmk.schedule_downtime`,
  brand icon and logo, tests and CI.

[Unreleased]: https://github.com/Creepers1312/home-assistant_checkmk/compare/v0.6.0-rc.1...HEAD
[0.6.0-rc.1]: https://github.com/Creepers1312/home-assistant_checkmk/compare/v0.5.0-rc.1...v0.6.0-rc.1
[0.5.0-rc.1]: https://github.com/Creepers1312/home-assistant_checkmk/compare/v0.4.0...v0.5.0-rc.1
[0.4.0]: https://github.com/Creepers1312/home-assistant_checkmk/compare/v0.3.0...v0.4.0
