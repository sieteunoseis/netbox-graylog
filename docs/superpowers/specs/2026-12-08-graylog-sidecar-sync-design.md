# Graylog Sidecar Sync: Design

Date: 2026-12-08
Plugin: netbox-graylog (currently 1.2.0, no database models)
Target release: 1.3.0

## Intent

Graylog only shows a managed sidecar while it is talking to Graylog. When a sidecar breaks, Graylog may keep listing it as running even though a collector is crash-looping or the service is stuck. When a sidecar is uninstalled or stays silent long enough, Graylog drops it from the list altogether. Either way, nothing says which server stopped sending logs. On 2026-12-08 we found three cases by hand:

- an expired API token (smsteprdwb8a, 401 since 11-20)
- a service stuck in StopPending (AceyusWebA)
- a filebeat config crash-loop (informreccti2)

The plugin will sync Graylog's sidecar list into NetBox so that:

1. **Broken sidecars stand out**: a failing collector, an inactive sidecar, or one that has gone missing.
2. **Each server has an inventory record**: whether it has a sidecar, which version, which collectors, and when it was last seen.
3. **A sidecar that disappears is still recorded**. NetBox keeps the record after Graylog forgets it, so "went missing" is visible.
4. **Servers that NetBox expects to log but that are silent in Graylog are listed natively**: a port of the Windmill device diff (see Coverage check), annotated with sidecar state.
5. **The sync itself is visible**: a page shows the sync job and its status (last run, success or failure, counts, errors) and has a manual "Sync now".

## Goals

- A `GraylogSidecar` model: one row per Graylog sidecar node, linked to its NetBox Device or VirtualMachine when it can be matched.
- A background sync on the NetBox worker, every `sidecar_sync_interval` minutes (default 60; 0 = manual only), plus "Sync now".
- A sync status page: job name, interval, next scheduled run, the last run's status, start and end time, duration, result counts, and error text. It also lists recent runs (last 20) with links to NetBox's core Job pages and has a "Sync now" button.
- A Sidecars list page with filters: status (running / failing / inactive / missing), OS, matched or unmatched, version. Plus a detail page.
- A sidecar panel on Device and VM detail pages, empty when the object has no sidecar.
- A dashboard widget showing counts by status, with failing and missing highlighted.
- REST API, read-only: list and detail for sidecars.

## Non-goals

- Controlling sidecars (restart, config edits). Windmill's `f/PWSH/graylog_sidecar_control` does restarts.
- Alerting or notifications. The REST API makes it possible later.
- Full status history beyond `first_seen`, `last_seen` and `missing_since`, plus changelog entries when the status changes.
- Managing Graylog sidecar configurations or assignments from NetBox.

## Anti-goals (a failure even if it works)

- **Changelog flood.** `last_seen` changes every hour for every sidecar. Recording each of those as an ObjectChange (about 20 sidecars × 24 runs a day) would bury real changes. Only meaningful changes may be change-logged.
- **Deleting records when a sidecar disappears.** That would recreate the exact blind spot this exists to fix.
- **Breaking the existing Logs tab or widget** when the sidecar API fails or the token lacks permission.
- **Duplicate syncs from dev and prod.** Both instances share one database, so two system jobs would write the same rows.

## Constraints

- NetBox v4.7.6 (prod and dev image `v4.7.6-5.1.2`). Set `min_version = "4.7.6"` on release, following the repo's CLAUDE.md.
- **Dev and prod share the PostgreSQL database.**
  - The migration runs once, from whichever instance starts the new code first. In practice that is dev, before the release.
  - The migration must be additive only (new table) so prod on 1.2.0 keeps working.
  - Dev's `plugins.py` must set `sidecar_sync_interval: 0` so only prod's worker syncs. Manual "Sync now" from dev is fine.
  - Test writes on dev follow the shared-DB rule: inside `atomic()` and then raise, unless a real sync is intended.
- The Graylog API token in the plugin config (`graylog_api_token`) needs sidecar read permission (`sidecars:read`). If the API returns 401 or 403, the job fails with a clear message ("token lacks sidecar read permission"). Nothing else in the plugin is affected.
- Graylog API: `GET /api/sidecars/all`, Basic auth `<token>:token`, header `X-Requested-By`. Per sidecar it returns:
  - `node_id`, `node_name`, `sidecar_version`, `last_seen`, `active`
  - `node_details.operating_system`, `node_details.ip`
  - `node_details.status.status` (0 running, 1 unknown, 2 failing, 3 stopped)
  - `node_details.status.message`
  - `node_details.status.collectors[]` (`collector_id`, `status`, `message`, `verbose_message`)
  - `assignments[]` (`collector_id`, `configuration_id`)
- Lint follows the repo's CLAUDE.md: black, isort, flake8.

## Approaches considered

| | Approach | Trade-off | Decision |
|---|---|---|---|
| A | Plugin model `GraylogSidecar`, hourly JobRunner sync, its own list, detail and status pages, plus a panel on Device and VM pages | Needs the plugin's first migrations, and the dev/prod shared DB needs care. It is the only option that keeps a record after Graylog forgets a sidecar, holds per-collector detail, and has its own sync status. | **Chosen** by the user |
| B | Custom fields on Device and VM (`sidecar_status`, `sidecar_version`, `sidecar_last_seen`) | No new pages, and the fields appear in existing tables. But collector detail and "missing since" don't fit, and hourly `last_seen` writes flood the changelog. | Rejected |
| C | Windmill-only report | No NetBox inventory; the user asked for it in NetBox | Rejected |

## Design

### Model `GraylogSidecar` (NetBoxModel)

| Field | Type | Notes |
|---|---|---|
| `node_id` | Char, unique | Graylog sidecar node ID, the sync key |
| `node_name` | Char | as reported, e.g. `smsteprdwb8a.ohsu.edu` |
| `assigned_object_type` / `assigned_object_id` / `assigned_object` | GenericFK, nullable | limited to `dcim.device` and `virtualization.virtualmachine` |
| `operating_system` | Char | `Windows` / `Linux` |
| `ip_address` | Char, blank | from `node_details.ip` |
| `sidecar_version` | Char | |
| `status` | Char choices | `running`, `failing`, `stopped`, `unknown`, `inactive`, `missing` (see derivation) |
| `status_message` | Char, blank | e.g. `2 running / 0 stopped / 1 failing` |
| `collectors` | JSON | list of `{collector_id, name, configuration, status, message}`; name and configuration resolved from Graylog collectors and configurations |
| `first_seen` | DateTime | set on create |
| `last_seen` | DateTime | Graylog's `last_seen` |
| `missing_since` | DateTime, null | set when absent from the API; cleared when it reappears |
| `last_synced` | DateTime | the sync run that last touched the row |

Status derivation:
- `missing`: not in the API response
- `inactive`: listed with `active=false`
- otherwise, the mapped `node_details.status.status`

### Matching to NetBox objects

In order:
1. Normalize `node_name`: lowercase, strip the domain. Look for an exact match on Device name, then VirtualMachine name, also normalized and case-insensitive.
2. Otherwise, match `node_details.ip` against `primary_ip4` on devices and VMs.
3. Otherwise, leave the sidecar unassigned (`unmatched`). The row is still stored and shown.

A match that was edited by hand is not overwritten. *Builder's call:* a manual assignment is kept when automatic matching finds nothing, and replaced only when matching finds a different object. Record that in the sync result.

### Sync job

`SidecarSyncJob(JobRunner)` with `Meta.name = "Graylog sidecar sync"`.
- It is a `system_job(interval=sidecar_sync_interval)` when the interval is above 0. Same pattern as `netbox_vitalqip/jobs.py`.
- The run:
  1. Fetch `/api/sidecars/all`. Also fetch collectors and configurations, cached per run, to name the collectors.
  2. Upsert by `node_id` and match each sidecar to an object.
  3. Mark every stored sidecar that is absent from the response as `missing`. Set `missing_since` only if it isn't already set.
  4. Write `job.data` = `{total, running, failing, inactive, missing, unmatched, created, status_changed, errors: [...]}`.
- Raise on API failure, so the core Job shows Errored and the status page shows the message.

**Changelog control.**
- Fields that change every run (`last_seen`, `last_synced`, `collectors` messages when the status is unchanged) are written with `QuerySet.update()`, so they don't create ObjectChange records.
- These go through `save()` with change logging (`snapshot()`): create, a status change, an assigned-object change, a version change, and missing/back.

### Settings (`default_settings`)

- `sidecar_sync_interval`: 60. Minutes; 0 means manual only. **Dev sets 0.**
- `sync_user`: "" (username). Scheduled runs make their changelog writes as this user, the same way netbox-vitalqip uses `dns_sync_user` (prod: wordenj). A manual run uses whoever clicked. *Builder's call*, copied from vitalqip.
- `sidecar_missing_grace`: 0. *Builder's call*, left at 0: Graylog already applies its own inactive threshold before dropping a node.

### Pages and navigation

- Menu group "Sidecars" with items "Sidecars" (list) and "Sidecar Sync" (status page). It goes under the existing Graylog menu, or the shared Plugins menu when `top_level_menu` is False.
- **Sidecars list**: standard NetBox ObjectListView (table, filterset, filter form).
  - Columns: name, assigned object, OS, version, status badge, collectors summary ("3/3 running"), last seen, missing since.
  - Badge colours, using `text-bg-*` per CLAUDE.md:
    - running = success
    - failing = danger
    - inactive / stopped = warning
    - missing = dark
    - unknown = secondary
- **Sidecar detail**:
  - Fields as listed.
  - A collectors table: name, configuration, status, message.
  - A link to the Graylog Sidecars page (`graylog_external_url`).
  - Assigned object link.
- **Device and VM panel**: a template extension (`right_page`) showing a compact sidecar card (status, version, last seen, collectors) that links to detail. It renders nothing when there's no sidecar.
- **Sidecar Sync status page**, which the user asked for:

```
Graylog sidecar sync                         [Sync now]
Schedule: every 60 min · Next run: 14:00
Last run: ✔ Completed  13:00:02 → 13:00:04 (2.1 s)
  20 sidecars · 18 running · 1 failing · 0 inactive · 1 missing · 0 unmatched
  created 0 · status changes 2
  (if errored: red alert with the error text)

Recent runs
 Started            Status     Duration  Summary                    Job
 2026-12-08 13:00   Completed  2.1s      20 / 1 failing / 1 missing  #4512
 2026-12-08 12:00   Errored    0.4s      401: token lacks sidecar…   #4507
```

  - The data comes from `core.Job` filtered on `name="Graylog sidecar sync"`, newest first, last 20. The next run is the scheduled pending Job.
  - "Sync now" requires `netbox_graylog.configure_graylog`. It posts and enqueues `SidecarSyncJob.enqueue(user=request.user)`, then redirects back with a message linking to the job.
  - The page polls about every 5 s while a run is pending or running. *Builder's call:* use a meta refresh or HTMX, not a custom JS build.
- **Dashboard widget** "Graylog Sidecars": counts by status, linking to the list filtered by status. It extends the existing `widgets.py`.

### Coverage check (Graylog ↔ NetBox device diff)

This brings the Windmill script `f/GRAYLOG/graylog_netbox_device_diff` into the plugin, the same way netbox-prtg 0.6.0 took in its PRTG diff. The user chose a **background job with a stored result** over a live page, because the Graylog searches take 10–25 s or more.

- `CoverageCheckJob(JobRunner)`, `Meta.name = "Graylog coverage check"`.
  - It is a system job every `coverage_check_interval` minutes (default 60; 0 = manual). **Dev sets 0.**
  - It has a "Run check now" button.
- **Graylog side**: `POST /api/search/aggregate`, terms on `source` over `coverage_lookback_hours` (12) and on `gl2_remote_ip` over `coverage_remote_ip_lookback_hours` (24).
  - Run sequentially, in **24 h absolute chunks**, merging the counts. Graylog's aggregate times out at about 60 s on multi-day all-message searches.
  - Group limit 10000, with a warning when it is hit.
  - Failed chunks are listed in the result. A run with zero sources is an error.
- **NetBox side**: ORM rather than REST, so there is no token. Read Devices, plus VMs when `coverage_include_vms` is set.
  - Filters: `coverage_status` ("active"), `coverage_tenants` (["ohsu"]), `coverage_roles` ([] = all), `coverage_tag`, `coverage_exclude_roles` (["Wireless Voice Badge", "Hypervisor", "Voice Gateway"]), `coverage_exclude_names`.
  - `coverage_require_primary_ip` (True).
  - Use `.only()` and `select_related`, and defer `config_context`, per the CLAUDE.md best practices.
- **Matching**, ported unchanged:
  1. Normalized name (lowercase, domain stripped).
  2. Interface-suffixed source (`<name>-…`, e.g. `msbagw10-g-0-1`).
  3. Primary IP against a source IP or `gl2_remote_ip`.
  - In the reverse direction, OOB IPs count as known (iLO syslog).
- **Result** in `job.data`:
  - Summary counts: checked, matched by method, excluded, skipped (no IP), missing, unknown sources, failed chunks.
  - `missing` rows: kind, id, name, role, site, tenant, primary IP, plus **sidecar context** from `GraylogSidecar`: "has sidecar: <status>", "had sidecar, missing since <date>", or "no sidecar". That tells you why the server is silent.
  - `unknown_sources` rows: source and message count.
- **Page** "Coverage": reads the latest completed check, renders instantly, and shows the run time.
  - Two tabs:
    1. NetBox missing from Graylog
    2. Graylog sources not in NetBox
  - Filters (in Python over the stored rows): role, site, kind, sidecar state, text search.
  - The run status and history appear on the shared sync status page, below.
- Read-only. No create or edit actions. The existing note stands: check IPAM before adding a "missing" device, because name mismatches like aphlagw01 vs APHLagw01 exist.
- Once this is live on prod, the Windmill script can be retired. That is the user's call and not part of this work.

### Sync status page covers both jobs

The "Sidecar Sync" page becomes **"Graylog Jobs"**. It has one block per job (sidecar sync, coverage check), each with its schedule, last run, counts, error text and run-now button, followed by a combined recent-runs table with a Job column.

### REST API

A read-only `GraylogSidecarViewSet` at `/api/plugins/graylog/sidecars/`, with the filterset. The serializer includes the assigned object (brief) and `collectors`.

### Permissions

- View: `netbox_graylog.view_graylogsidecar` (standard).
- Sync now: the existing `netbox_graylog.configure_graylog`.

### Release notes

- Version 1.3.0, set in `pyproject.toml` and `__init__.py`.
- CHANGELOG "Added" entry.
- README section with the token permission requirement and the `sidecar_sync_interval` setting.
- Update `min_version` to 4.7.6.
- Templates are included by the existing package-data config.

## Left to the builder

- The exact filterset fields and table default columns.
- Whether to fetch collector and configuration names in the same run, or show IDs when those calls fail. Prefer names, and fall back to IDs.
- Test layout: unit-test status derivation, matching and missing marking with a mocked client. No live Graylog in tests.
