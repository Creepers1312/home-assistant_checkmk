# Changelog

All notable changes to this project are documented here. The format
follows [Keep a Changelog](https://keepachangelog.com/en/1.1.0/) and the
project uses [Semantic Versioning](https://semver.org/).

The release workflow copies the section of the tagged version into the
GitHub release notes, so keep the `## [X.Y.Z] - YYYY-MM-DD` headings.

## [Unreleased]

## [0.5.0-rc.1] - 2026-05-25

### Added
- Host devices are linked to the same physical device of other
  integrations through MAC addresses parsed from interface checks.

## [0.4.0] - 2026-05-24

### Added
- Host and service include/exclude glob filters in the options flow.

### Changed
- **Breaking:** one entity per Checkmk service (enum status sensor).
  The per-service problem binary sensors were removed.
- Trimmed the diagnostic-visible metric tier.

## [0.3.0] - 2026-05-23

### Added
- Perfdata metric names are mapped to Home Assistant units and device
  classes (`METRIC_SPECS`).
- Three-tier visibility policy for metric sensors.

### Removed
- `reschedule_check` service - the Checkmk REST API does not offer it.

## [0.2.1] - 2026-05-23

### Added
- Binary sensors, `checkmk.acknowledge` and `checkmk.schedule_downtime`
  services, tests and CI.
- Bundled brand icon and logo.

## [0.1.0] - 2026-05-22

### Added
- Initial release: config flow, host/service/summary sensors.

[Unreleased]: https://github.com/Creepers1312/home-assistant_checkmk/compare/v0.5.0-rc.1...HEAD
[0.5.0-rc.1]: https://github.com/Creepers1312/home-assistant_checkmk/releases/tag/v0.5.0-rc.1
