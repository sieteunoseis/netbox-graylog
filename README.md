# NetBox Graylog Plugin

<img src="docs/icon.png" alt="NetBox Graylog Plugin" width="100" align="right">

A NetBox plugin that displays recent Graylog logs in Device and VirtualMachine detail pages.

![NetBox Version](https://img.shields.io/badge/NetBox-4.0+-blue)
![Python Version](https://img.shields.io/badge/Python-3.10+-green)
[![License](https://img.shields.io/badge/License-Apache%202.0-blue.svg)](https://opensource.org/licenses/Apache-2.0)
[![CI](https://github.com/sieteunoseis/netbox-graylog/actions/workflows/ci.yml/badge.svg)](https://github.com/sieteunoseis/netbox-graylog/actions/workflows/ci.yml)
[![PyPI](https://img.shields.io/pypi/v/netbox-graylog)](https://pypi.org/project/netbox-graylog/)

## Features

- **Logs Tab**: Adds a "Logs" tab to Device and VirtualMachine detail pages
- **Time Range Selection**: Quick buttons for 5m, 15m, 1h, 4h, 24h, and 7d time ranges
- **Smart Search**: Searches by hostname first, falls back to primary IP if no results
- **Caching**: Caches API responses to reduce load on Graylog
- **Error Handling**: Graceful degradation when Graylog is unavailable
- **Sidecar inventory**: Graylog managed sidecars synced into NetBox hourly, linked to their Device/VM; a sidecar Graylog stops listing stays recorded as **missing**
- **Coverage check**: lists NetBox devices/VMs that sent nothing to Graylog, and Graylog sources NetBox doesn't know, with each server's sidecar state
- **Graylog Jobs page**: schedule, last run, counts, errors and recent runs of both background jobs, with run-now buttons
- **Sidecar panel and widget**: sidecar card on Device/VM pages; "Graylog Sidecars" dashboard widget with counts per status
- **REST API**: read-only `/api/plugins/graylog/sidecars/`

## Screenshots

### Settings Page
Configure Graylog connection settings directly in the NetBox UI.

![Settings Page](https://raw.githubusercontent.com/sieteunoseis/netbox-graylog/main/screenshots/netbox-graylog-settings.png)

### Logs Tab
View Graylog logs directly on Device and VirtualMachine pages.

![Logs Tab](https://raw.githubusercontent.com/sieteunoseis/netbox-graylog/main/screenshots/netbox-graylog-logs.png)

### Dashboard Widget
Graylog summary widget showing total log volume, errors, and warnings.

![Dashboard Widget](docs/widget-graylog-summary.png)

## Requirements

- NetBox 4.0 or higher (tested on NetBox 4.x only)
- Graylog 4.0 or higher with API access
- Python 3.10+

> **Note:** This plugin is developed and tested exclusively on NetBox 4.x. It is not compatible with NetBox 3.x due to API and model changes.

## Installation

### From PyPI (when published)

```bash
pip install netbox-graylog
```

### From Source

```bash
git clone https://github.com/sieteunoseis/netbox-graylog.git
cd netbox-graylog
pip install -e .
```

### Docker Installation

Add to your NetBox Docker requirements file:

```bash
# requirements-extra.txt
netbox-graylog
```

Or for development:

```bash
# In docker-compose.override.yml, mount the plugin:
volumes:
  - /path/to/netbox-graylog:/opt/netbox/netbox/netbox_graylog
```

## Configuration

Add the plugin to your NetBox configuration:

```python
# configuration.py or plugins.py

PLUGINS = [
    'netbox_graylog',
]

PLUGINS_CONFIG = {
    'netbox_graylog': {
        # Required: Graylog API URL
        'graylog_url': 'http://graylog:9000',

        # Required: Graylog API token
        'graylog_api_token': 'your-api-token-here',

        # Optional settings with defaults:
        'log_limit': 50,           # Max logs to display
        'time_range': 3600,        # Default time range (1 hour)
        'timeout': 10,             # API timeout in seconds
        'cache_timeout': 60,       # Cache duration in seconds
        'search_field': 'source',  # Field to search (source or gl2_remote_ip)
        'use_fqdn': True,          # Use FQDN for hostname matching
        'fallback_to_ip': True,    # Try primary IP if hostname not found
    }
}
```

### Display Options

Optional `PLUGINS_CONFIG["netbox_graylog"]` keys that control where the plugin appears in the UI:

| Setting | Default | Description |
|---------|---------|-------------|
| `tab_weight` | `9004` | Position of this plugin's tab on object pages (lower = further left). Tabs with equal weight fall back to registration order. |
| `top_level_menu` | `True` | `True` = own top-level sidebar menu. `False` = items listed under the shared **Plugins** menu, to shorten the sidebar. |

### Graylog API Token

1. Log into Graylog as an admin user
2. Go to **System** → **Users and Teams** → **Your User**
3. Click **Edit Tokens**
4. Create a new token with at least these permissions:
   - `searches:relative`
   - `streams:read` (if filtering by stream)
   - `sidecars:read` (sidecar sync; the "Sidecar Reader" role). Without it the sidecar sync job errors with "token lacks permission … sidecars:read"; the Logs tab is unaffected.
   - `searches:absolute` (coverage check aggregations)

## Usage

Once installed and configured:

1. Navigate to any Device or VirtualMachine in NetBox
2. Click the **Logs** tab
3. View recent logs from Graylog
4. Use the time range buttons to adjust the search window

### Search Behavior

The plugin searches for logs using this strategy:

1. **Hostname search**: `source:{device.name}`
2. **IP fallback** (if enabled and no results): `gl2_remote_ip:{primary_ip}`
3. **Source IP fallback**: `source:{primary_ip}`

## Sidecar Sync and Coverage Check

Two NetBox background jobs run on the NetBox worker (`Graylog → Graylog Jobs` shows their status and has run-now buttons):

- **Graylog sidecar sync** reads `/api/sidecars/all` and upserts one `GraylogSidecar` per node, matched to a Device or VM by name (lowercase, domain stripped) and then by primary IPv4. Sidecars Graylog no longer lists are kept and marked `missing`. Only meaningful changes are change-logged (create, status, assignment, version, missing/back); `last_seen` and collector messages are updated silently.
- **Graylog coverage check** aggregates Graylog `source` and `gl2_remote_ip` values in 24-hour chunks and compares them with NetBox devices/VMs. Results are on `Graylog → Coverage`.

| Setting | Default | Description |
|---------|---------|-------------|
| `sidecar_sync_interval` | `60` | Minutes between sidecar syncs; `0` = manual only |
| `sync_user` | `""` | Username scheduled runs are change-logged as (manual runs use whoever clicked) |
| `coverage_check_interval` | `60` | Minutes between coverage checks; `0` = manual only |
| `coverage_lookback_hours` | `12` | Window for Graylog `source` values |
| `coverage_remote_ip_lookback_hours` | `24` | Window for `gl2_remote_ip` values; `0` = skip |
| `coverage_include_vms` | `True` | Check virtual machines as well as devices |
| `coverage_require_primary_ip` | `True` | Skip objects without a primary IP |
| `coverage_status` | `"active"` | NetBox status to check |
| `coverage_tenants` | `["ohsu"]` | Tenant slugs; empty = all |
| `coverage_roles` | `[]` | Role slugs; empty = all |
| `coverage_tag` | `""` | Only objects with this tag slug |
| `coverage_exclude_roles` | `["Wireless Voice Badge", "Hypervisor", "Voice Gateway"]` | Role names never expected to log |
| `coverage_exclude_names` | `[]` | Object names to skip |

**Set both intervals to `0` on any second NetBox instance that shares the database**, so only one worker runs the scheduled jobs.

## Troubleshooting

### No logs appearing

- Verify the device name in NetBox matches the `source` field in Graylog
- Check if logs are being sent with FQDN or shortname
- Try disabling `use_fqdn` if your devices use shortnames
- Enable `fallback_to_ip` to search by IP address

### Connection errors

- Verify `graylog_url` is accessible from NetBox container
- Check that the API token has correct permissions
- For Docker, ensure both containers are on the same network

### Authentication errors

- Verify the API token is valid and not expired
- Check Graylog user has required permissions

## Development

### Setup

```bash
git clone https://github.com/sieteunoseis/netbox-graylog.git
cd netbox-graylog
pip install -e ".[dev]"
```

### Code Style

```bash
black netbox_graylog/
flake8 netbox_graylog/
```

## Documentation

Full documentation is available in the [GitHub Wiki](https://github.com/sieteunoseis/netbox-graylog/wiki).

## Changelog

See [CHANGELOG.md](CHANGELOG.md) for release history and breaking changes.

## License

Apache License 2.0 - See [LICENSE](LICENSE) for details.

## Contributing

Contributions are welcome! Please:

1. Fork the repository
2. Create a feature branch
3. Submit a pull request

## Support

If you find this plugin helpful, consider supporting development:

[![Buy Me A Coffee](https://img.shields.io/badge/Buy%20Me%20A%20Coffee-support-yellow?style=flat&logo=buy-me-a-coffee)](https://buymeacoffee.com/automatebldrs)

## Credits

Inspired by the [LibreNMS Graylog integration](https://docs.librenms.org/Extensions/Graylog/).
