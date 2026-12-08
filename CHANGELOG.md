# Changelog

All notable changes to this project will be documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/),
and this project adheres to [Semantic Versioning](https://semver.org/spec/v2.0.0.html).

## [Unreleased]

## [1.3.0] - 2026-12-08

### Added
- Graylog sidecar inventory (`GraylogSidecar`): hourly "Graylog sidecar sync" job copies Graylog's managed sidecars into NetBox, matched to Devices/VMs; sidecars Graylog drops are kept and marked missing; only meaningful changes are change-logged
- "Graylog coverage check" job: NetBox devices/VMs silent in Graylog and Graylog sources unknown to NetBox, with sidecar state (native port of the Windmill device diff)
- Graylog Jobs page (schedule, last run, counts, errors, recent runs, run-now) and Coverage page
- Sidecar list/detail pages, sidecar card on Device/VM pages, "Graylog Sidecars" dashboard widget
- Read-only REST API `/api/plugins/graylog/sidecars/`
- Settings `sidecar_sync_interval`, `sync_user` and `coverage_*`

### Changed
- `min_version` set to 4.7.6 (the NetBox version this release was tested on)

## [1.2.0] - 2026-11-17

### Added
- `tab_weight` setting (default `9004`) to control where this plugin's tab sits on object pages, so tab order can be set in config instead of code
- `top_level_menu` setting (default `True`); set `False` to list this plugin's menu items under the shared "Plugins" menu instead of its own top-level sidebar menu

### Changed
- Plugin display name shortened to "Graylog" (was "NetBox Graylog") so it matches the sidebar menu label

## [1.1.9] - 2026-05-05

### Fixed

- Fix `ProgrammingError: relation "netbox_graylog_graylog" does not exist` on NetBox 4.5+ when navigating to `/core/system/`. The unmanaged permission-anchor model is now flagged with `_netbox_private = True`, and a data migration sets `ObjectType.public = False` so NetBox's object-count loop excludes it.

## [1.1.0] - 2026-01-26

### Added

- **Virtual Chassis Support**
  - For Virtual Chassis members, log queries now use the chassis name (original hostname) instead of member-specific name
  - Example: Member "switch.2" queries logs using "switch" to find logs from the stack
- **Combined OR Query for Hostname and IP**
  - Queries now search hostname AND IP address simultaneously using OR
  - Shows full query in UI: `(source:hostname* OR gl2_remote_ip:ip OR source:ip)`
  - Improves search reliability without requiring separate fallback searches

### Changed

- Query display now shows "combined" search type when using OR query
- Device name preserved in results for better debugging

## [1.0.2] - 2025-01-24

### Fixed

- Version alignment for PyPI release

## [1.0.1] - 2025-01-21

### Fixed
- Fixed version alignment between pyproject.toml and git tags
- Updated changelog with proper version history

## [1.0.0] - 2025-01-21

### Added

- **Logs Tab**
  - Adds "Logs" tab to Device and VirtualMachine detail pages
  - Displays recent logs from Graylog in real-time
  - Configurable log limit (default: 50 entries)

- **Time Range Selection**
  - Quick buttons for common time ranges: 5m, 15m, 1h, 4h, 24h, 7d
  - Configurable default time range

- **Smart Search**
  - Primary search by hostname (source field)
  - Automatic fallback to primary IP if hostname returns no results
  - Configurable search field (source or gl2_remote_ip)
  - FQDN support with configurable toggle

- **Performance**
  - API response caching to reduce load on Graylog
  - Configurable timeout and cache duration
  - Graceful error handling when Graylog is unavailable

- **Settings Page**
  - View current configuration
  - Test connection button
  - Configuration help with example

### Technical

- Built for NetBox 4.0+ (not compatible with NetBox 3.x)
- Requires Graylog 4.0+ with API access
- Python 3.10+ required
- Apache 2.0 license

[Unreleased]: https://github.com/sieteunoseis/netbox-graylog/compare/v1.1.0...HEAD
[1.1.0]: https://github.com/sieteunoseis/netbox-graylog/compare/v1.0.2...v1.1.0
[1.0.2]: https://github.com/sieteunoseis/netbox-graylog/compare/v1.0.1...v1.0.2
[1.0.1]: https://github.com/sieteunoseis/netbox-graylog/compare/v1.0.0...v1.0.1
[1.0.0]: https://github.com/sieteunoseis/netbox-graylog/releases/tag/v1.0.0
