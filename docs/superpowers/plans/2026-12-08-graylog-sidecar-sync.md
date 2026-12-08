# Graylog Sidecar Sync + Coverage Check Implementation Plan

> **For agentic workers:** REQUIRED SUB-SKILL: Use superpowers:subagent-driven-development (recommended) or superpowers:executing-plans to implement this plan task-by-task. Steps use checkbox (`- [ ]`) syntax for tracking.

**Goal:** netbox-graylog 1.3.0 adds three things:
- a `GraylogSidecar` inventory, synced hourly from Graylog, that keeps sidecars Graylog has dropped and marks them missing
- a native Graylog↔NetBox coverage check
- a "Graylog Jobs" page showing both jobs' status

**Architecture:**
- Pure, Django-free logic lives in one module (`logic.py`) and is unit-tested with pytest: name normalization, matching, status derivation, chunking, and the coverage diff.
- Thin Django services wrap it:
  - `sidecar_sync.py` / `coverage.py` handle ORM, changelog and the client.
  - They run as two NetBox `JobRunner` system jobs.
- UI pieces follow the NetBox generic-view pattern, and the jobs page follows `netbox_vitalqip`.

**Tech Stack:** NetBox 4.7.6 plugin API (`NetBoxModel`, `JobRunner`/`system_job`, generic views, `PluginTemplateExtension`, `register_widget`, NetBox REST), Django ORM, `requests`, pytest.

**Spec:** `docs/superpowers/specs/2026-12-08-graylog-sidecar-sync-design.md`

## Global Constraints

- NetBox image `v4.7.6-5.1.2`. Set `min_version = "4.7.6"` at release (Task 9).
- Version `1.3.0` in both `pyproject.toml` and `netbox_graylog/__init__.py`.
- **Dev and prod share PostgreSQL.**
  - Any write from dev lands in prod.
  - Test writes go inside `transaction.atomic()` and then raise, unless a real sync was approved.
  - Restarting netbox-dev with the new code **runs the migration against the shared database**. That is a checkpoint (Task 3).
- Dev has **no worker container** (`netbox-dev-netbox-1` only). On dev, enqueued jobs never run, so exercise services directly with `manage.py nbshell`. Prod's worker is `netbox-netbox-worker-1`.
- Dev `plugins.py` sets `sidecar_sync_interval: 0` and `coverage_check_interval: 0`.
- New Graylog client methods **raise** `GraylogAPIError`. They don't return `{"error": ...}` dicts, because jobs must fail visibly. Existing methods stay unchanged.
- Changelog:
  - Use `snapshot()` + `save()` inside `event_tracking`, only for: create, status change, assigned-object change, version change, and missing or back.
  - Write heartbeat fields (`last_seen`, `last_synced`, `collectors`, `status_message`, `ip_address`) with `QuerySet.update()`.
- Badges use `text-bg-*`: running=success, failing=danger, inactive/stopped=warning, missing=dark, unknown=secondary.
- Lint before every commit: `black netbox_graylog/ && isort netbox_graylog/ && flake8 netbox_graylog/`, using the repo venv. pyproject sets line length 120.
- Commit as the repo's local identity (sieteunoseis). Don't push or tag until Task 9, and only with the user's OK.
- Restart netbox-dev after template edits. Granian caches templates.

## Review Focus

1. **Sidecar name with FQDN or different case** (`smsteprdwb8a.ohsu.edu`, `AceyusWebA`) should still match the NetBox VM `smsteprdwb8a` / `aceyusweba`. Pinned in Task 1 `test_match_fqdn_and_case`.
2. **A sidecar absent from Graylog for two runs in a row** keeps its original `missing_since`, and gets no second changelog entry. Pinned in Task 1 `test_missing_transitions_*`.
3. **Graylog returns 401/403 on `/api/sidecars/all`** (token lacks permission). The job errors with "token lacks sidecar read permission". The Logs tab and existing widget keep working. Pinned in Task 2's live check and Task 4's error mapping.
4. **One Graylog aggregate chunk times out.** The coverage check still completes with that chunk listed in `failed_chunks`. Only zero sources overall is an error. Pinned in Task 1 `test_coverage_*` and Task 5.
5. **The sidecar is unmatched, or a NetBox object was deleted later.** The row is still listed with "unmatched", and the panel and coverage never crash on a dangling GenericFK. Pinned in Task 4 (null-safe assignment) and Task 7 (panel queries by content type and ID).

---

### Task 0: Preflight: the plugin token can read sidecars

**Files:** none.

- [ ] **Step 1: Read-only API check from netbox-dev, using the plugin's configured token**

Run:
```bash
docker exec netbox-dev-netbox-1 /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py nbshell -c "
import requests; from django.conf import settings as s; c=s.PLUGINS_CONFIG['netbox_graylog']
r=requests.get(c['graylog_url'].rstrip('/')+'/api/sidecars/all',auth=(c['graylog_api_token'],'token'),headers={'Accept':'application/json','X-Requested-By':'netbox'},timeout=15)
print(r.status_code, len(r.json().get('sidecars',[])) if r.ok else r.text[:200])"
```
Expected: `200 20` (or the current sidecar count).
- **If it's 401 or 403: STOP.** Tell the user the token needs the `sidecars:read` permission (Graylog → System → Users → the token's user → Roles: "Sidecar Reader"). Don't continue until the check passes.
- Also confirm the aggregate endpoint works with a 1-hour window: `POST /api/search/aggregate` with `{"query":"*","timerange":{"type":"relative","range":3600},"group_by":[{"field":"source","limit":10}],"metrics":[{"function":"count"}]}`. Expected: 200 with `datarows`.

- [ ] **Step 2: Set up the test tooling**

Run: `cd ~/development/netbox/netbox-graylog && .venv/bin/pip install -q pytest black isort flake8 && .venv/bin/pytest --version`
Expected: a pytest version prints.

---

### Task 1: Pure logic module + unit tests

**Files:**
- Create: `netbox_graylog/logic.py`. It must use **no Django or NetBox imports and no relative imports**, because the tests load it by file path.
- Create: `tests/conftest.py`. It loads `netbox_graylog/logic.py` via `importlib.util.spec_from_file_location("logic", ...)` and exposes it as the fixture `logic`. This bypasses the package `__init__`, which imports NetBox.
- Create: `tests/test_logic.py`

**Interfaces (Produces):**
- `normalize_name(raw: str | None) -> str`: lowercase, trimmed. IPs are kept whole. Otherwise the text before the first `.`.
- `is_ip(s: str) -> bool`: dotted IPv4.
- `STATUS_CODES = {0: "running", 1: "unknown", 2: "failing", 3: "stopped"}`
- `derive_status(active: bool, status_code: int | None) -> str`: `"inactive"` if not active, else `STATUS_CODES.get(code, "unknown")`.
- `parse_sidecar(row: dict, collector_names: dict[str, str], config_names: dict[str, str]) -> dict`
  - Keys: `node_id, node_name, operating_system, ip_address, sidecar_version, active, status, status_message, last_seen (aware datetime | None), collectors`.
  - `collectors` is a `list[{"collector_id", "name", "configuration", "status", "message"}]`.
    - `status` goes through `STATUS_CODES`.
    - `name` falls back to `collector_id`.
    - `configuration` is resolved via the `assignments[]` entry with the same `collector_id`, falling back to the configuration ID or `""`.
  - Inputs come from `node_details.operating_system`, `.ip`, `.status.status`, `.status.message`, `.status.collectors[]` (`collector_id`, `status`, `message`). Missing `node_details` or `status` yields `status="unknown"` and empty collectors.
- `index_objects(objs: list[dict]) -> tuple[dict[str, tuple[str, int]], dict[str, tuple[str, int]]]`
  - Each `obj` has the keys `kind` (`"device"`/`"vm"`), `id`, `name`, `primary_ip`, `oob_ip`.
  - Returns `(by_name, by_ip)`, where `by_name` is keyed by `normalize_name(name)`.
  - When a device and a VM share a name, the **device wins**.
  - `by_ip` holds primary IPs only.
- `match_object(node_name: str, ip: str | None, by_name: dict, by_ip: dict) -> tuple[str, int] | None`: by normalized name, then by IP.
- `missing_transitions(stored: dict[str, bool], seen: set[str]) -> tuple[set[str], set[str]]`
  - `stored` maps `node_id` → currently missing.
  - Returns `(newly_missing, back)`. A node already missing that is still unseen is in neither set.
- `time_chunks(start: datetime, end: datetime, hours: int = 24) -> list[tuple[datetime, datetime]]`: newest first, the last chunk clipped to `start`.
- `compute_coverage(sources: dict[str, int], remote_ips: dict[str, int], objs: list[dict], sidecar_states: dict[tuple[str, int], str]) -> dict`
  - A port of the Windmill script's matching:
    - name
    - then a source starting with `name + "-"` (interface suffix)
    - then primary IP against an IP-shaped source or `remote_ips`
  - Returns `{"summary": {"checked", "matched_by": {"name", "suffix", "ip"}, "missing", "unknown_sources"}, "missing": [...], "unknown_sources": [...]}`.
  - `missing` rows are the obj dict plus `"sidecar"`: `sidecar_states.get((kind, id), "none")`. Sorted by role, then name.
  - `unknown_sources` covers every source not matched in the forward pass, not a NetBox name or name prefix, and, for IP sources, not a primary or OOB IP. Rows are `{"source", "messages"}`, sorted by messages descending.

- [ ] **Step 1: Write the failing tests** in `tests/test_logic.py`:

```python
def test_normalize(logic):
    assert logic.normalize_name("smsteprdwb8a.ohsu.edu") == "smsteprdwb8a"
    assert logic.normalize_name(" AceyusWebA ") == "aceyusweba"
    assert logic.normalize_name("10.1.2.3") == "10.1.2.3"
    assert logic.normalize_name(None) == ""

def test_derive_status(logic):
    assert logic.derive_status(False, 0) == "inactive"
    assert logic.derive_status(True, 2) == "failing"
    assert logic.derive_status(True, None) == "unknown"

def test_parse_sidecar_collectors(logic):
    row = {"node_id": "n1", "node_name": "AceyusWebA", "sidecar_version": "1.5.1", "active": True,
           "last_seen": "2026-12-08T19:05:17.492Z",
           "assignments": [{"collector_id": "c1", "configuration_id": "cfg1"}],
           "node_details": {"operating_system": "Windows", "ip": "10.0.0.5",
                            "status": {"status": 2, "message": "1 running / 0 stopped / 1 failing",
                                       "collectors": [{"collector_id": "c1", "status": 2, "message": "Backend finished unexpectedly"}]}}}
    p = logic.parse_sidecar(row, {"c1": "filebeat"}, {"cfg1": "Inform Log Collector"})
    assert p["status"] == "failing" and p["ip_address"] == "10.0.0.5" and p["last_seen"].tzinfo is not None
    assert p["collectors"] == [{"collector_id": "c1", "name": "filebeat", "configuration": "Inform Log Collector",
                                "status": "failing", "message": "Backend finished unexpectedly"}]

def test_parse_sidecar_no_details(logic):
    p = logic.parse_sidecar({"node_id": "n2", "node_name": "x", "active": True}, {}, {})
    assert p["status"] == "unknown" and p["collectors"] == []

def test_match_fqdn_and_case(logic):
    by_name, by_ip = logic.index_objects([{"kind": "vm", "id": 7, "name": "smsteprdwb8a", "primary_ip": "10.9.9.9", "oob_ip": None},
                                          {"kind": "vm", "id": 8, "name": "aceyusweba", "primary_ip": None, "oob_ip": None}])
    assert logic.match_object("smsteprdwb8a.ohsu.edu", None, by_name, by_ip) == ("vm", 7)
    assert logic.match_object("AceyusWebA", None, by_name, by_ip) == ("vm", 8)
    assert logic.match_object("renamed-host", "10.9.9.9", by_name, by_ip) == ("vm", 7)
    assert logic.match_object("nothing", "1.1.1.1", by_name, by_ip) is None

def test_device_wins_name_tie(logic):
    by_name, _ = logic.index_objects([{"kind": "vm", "id": 1, "name": "x", "primary_ip": None, "oob_ip": None},
                                      {"kind": "device", "id": 2, "name": "X", "primary_ip": None, "oob_ip": None}])
    assert by_name["x"] == ("device", 2)

def test_missing_transitions_new_and_back(logic):
    assert logic.missing_transitions({"a": False, "b": True}, {"b"}) == ({"a"}, {"b"})

def test_missing_transitions_still_missing_is_noop(logic):
    assert logic.missing_transitions({"a": True}, set()) == (set(), set())

def test_time_chunks(logic):
    from datetime import datetime, timedelta, timezone
    end = datetime(2026, 12, 8, 12, tzinfo=timezone.utc)
    ch = logic.time_chunks(end - timedelta(hours=30), end)
    assert ch == [(end - timedelta(hours=24), end), (end - timedelta(hours=30), end - timedelta(hours=24))]

def test_coverage_matching_and_sidecar_context(logic):
    objs = [{"kind": "device", "id": 1, "name": "msbagw10", "role": "Voice Gateway", "site": "MSB", "tenant": "OHSU", "primary_ip": "10.0.0.1", "oob_ip": None},
            {"kind": "vm", "id": 2, "name": "informreccti2", "role": "Server", "site": "DCW", "tenant": "OHSU", "primary_ip": "10.0.0.2", "oob_ip": None},
            {"kind": "vm", "id": 3, "name": "byip", "role": "Server", "site": "DCW", "tenant": "OHSU", "primary_ip": "10.0.0.3", "oob_ip": "10.0.9.3"},
            {"kind": "vm", "id": 4, "name": "inform1", "role": "Server", "site": "DCW", "tenant": "OHSU", "primary_ip": "10.0.0.4", "oob_ip": None}]
    r = logic.compute_coverage({"msbagw10-g-0-1": 5, "informreccti2.ohsu.edu": 9, "10.0.9.3": 2, "stranger": 40},
                               {"10.0.0.3": 3}, objs, {("vm", 4): "missing"})
    assert r["summary"]["matched_by"] == {"name": 1, "suffix": 1, "ip": 1}
    assert [m["name"] for m in r["missing"]] == ["inform1"] and r["missing"][0]["sidecar"] == "missing"
    assert r["unknown_sources"] == [{"source": "stranger", "messages": 40}]
```

- [ ] **Step 2: Run them and confirm they fail**

Run: `.venv/bin/pytest tests/test_logic.py -q`
Expected: FAIL (`logic.py` doesn't exist).

- [ ] **Step 3: Implement `netbox_graylog/logic.py`** to the Interfaces above.
  - Parse `last_seen` with `datetime.fromisoformat(s.replace("Z", "+00:00"))`.

- [ ] **Step 4: Run the tests and confirm they pass**

Run: `.venv/bin/pytest tests/test_logic.py -q`
Expected: all pass.

- [ ] **Step 5: Lint and commit**

```bash
.venv/bin/black netbox_graylog/ tests/ && .venv/bin/isort netbox_graylog/ tests/ && .venv/bin/flake8 netbox_graylog/
git add netbox_graylog/logic.py tests/ && git commit -m "Add pure sidecar/coverage logic with tests"
```

---

### Task 2: Graylog client methods

**Files:** Modify `netbox_graylog/graylog_client.py`. Add the following and leave existing methods untouched.

**Interfaces (Produces):**
- `class GraylogAPIError(Exception)` with the attribute `status_code: int | None`.
- `GraylogClient._request(method: str, path: str, *, json: dict | None = None, timeout: int | None = None) -> dict`
  - Raises `GraylogAPIError`.
  - On 401/403 the message is `"Graylog token lacks permission for {path} (HTTP {code}); sidecar sync needs sidecars:read"`.
  - With no token it raises `"Graylog API token not configured"`.
- `get_sidecars() -> list[dict]`: `GET /api/sidecars/all` → `["sidecars"]`.
- `get_collector_names() -> dict[str, str]`: `GET /api/sidecar/collectors` → `{id: name}`.
- `get_configuration_names() -> dict[str, str]`: `GET /api/sidecar/configurations?per_page=500` → `{id: name}`.
- `aggregate_terms(field: str, frm: datetime, to: datetime, limit: int = 10000, timeout: int = 75) -> dict[str, int]`
  - `POST /api/search/aggregate` with body `{"query": "*", "timerange": {"type": "absolute", "from": iso, "to": iso}, "group_by": [{"field": field, "limit": limit}], "metrics": [{"function": "count"}]}`.
  - Returns `{key: count}` from `datarows`, skipping empty keys.

- [ ] **Step 1: Implement**, then run the live read-only check on dev:

```bash
docker restart netbox-dev-netbox-1
docker exec netbox-dev-netbox-1 /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py nbshell -c "
from datetime import datetime, timedelta, timezone
from netbox_graylog.graylog_client import GraylogClient
c=GraylogClient(); s=c.get_sidecars(); print(len(s), len(c.get_collector_names()), len(c.get_configuration_names()))
now=datetime.now(timezone.utc); print(len(c.aggregate_terms('source', now-timedelta(hours=1), now)))"
```
Expected: four numbers, roughly `20 <n> <n> <~150-190>`, and no traceback.

- [ ] **Step 2: Lint and commit**: `git commit -am "Graylog client: sidecar + aggregate methods raising GraylogAPIError"`

---

### Task 3: Model, choices, migration (**checkpoint: shared DB**)

**Files:**
- Create: `netbox_graylog/choices.py`
  - `SidecarStatusChoices(ChoiceSet)` with values `running, failing, stopped, unknown, inactive, missing` and colours `green, red, orange, orange, gray, black`.
  - Also `SIDECAR_ASSIGNABLE_MODELS = Q(app_label="dcim", model="device") | Q(app_label="virtualization", model="virtualmachine")`.
- Modify: `netbox_graylog/models.py`. Add `GraylogSidecar(NetBoxModel)`:
  - Fields exactly as in the spec's model table.
  - `node_id` is unique, `ordering = ("node_name",)`.
  - GenericFK `assigned_object` (`assigned_object_type` FK to ContentType, `limit_choices_to=SIDECAR_ASSIGNABLE_MODELS`, nullable, `on_delete=PROTECT`; `assigned_object_id` PositiveBigInteger, nullable).
  - `get_absolute_url()` → `plugins:netbox_graylog:graylogsidecar`.
  - `get_status_color()`.
  - Keep the existing unmanaged `Graylog` stub model.
- Create: `netbox_graylog/migrations/0004_graylogsidecar.py`. Generate it in the dev container with `manage.py makemigrations netbox_graylog`, then copy it out with `docker cp`. It must be additive only.

- [ ] **Step 1: Write the model and choices, and generate the migration** without applying it:

```bash
docker exec netbox-dev-netbox-1 /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py makemigrations netbox_graylog --dry-run -v 3
```
Expected: one `CreateModel` for `GraylogSidecar` and nothing else. Then run it without `--dry-run`, `docker cp` the file into the repo, and inspect it.

- [ ] **Step 2: CHECKPOINT: ask the user before applying.**
  - Applying it creates the table `netbox_graylog_graylogsidecar` in the **shared prod database**. Prod on 1.2.0 ignores the table.
  - Once approved, run: `docker exec netbox-dev-netbox-1 /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py migrate netbox_graylog`
  - Expected: `Applying netbox_graylog.0004_graylogsidecar... OK`

- [ ] **Step 3: Lint and commit**: `git add netbox_graylog/choices.py netbox_graylog/models.py netbox_graylog/migrations/0004_graylogsidecar.py && git commit -m "Add GraylogSidecar model"`

---

### Task 4: Sidecar sync service + job + settings

**Files:**
- Create: `netbox_graylog/sidecar_sync.py`
- Create: `netbox_graylog/jobs.py`
- Modify: `netbox_graylog/__init__.py`
  - New `default_settings`: `sidecar_sync_interval: 60`, `sync_user: ""`, `coverage_check_interval: 60`, `coverage_lookback_hours: 12`, `coverage_remote_ip_lookback_hours: 24`, `coverage_include_vms: True`, `coverage_require_primary_ip: True`, `coverage_status: "active"`, `coverage_tenants: ["ohsu"]`, `coverage_roles: []`, `coverage_tag: ""`, `coverage_exclude_roles: ["Wireless Voice Badge", "Hypervisor", "Voice Gateway"]`, `coverage_exclude_names: []`.
  - Import `jobs` in `ready()` so `system_job` registers.

**Interfaces:**
- Consumes: `logic.parse_sidecar`, `logic.index_objects`, `logic.match_object`, `logic.missing_transitions` (Task 1); `GraylogClient.get_sidecars/get_collector_names/get_configuration_names`, `GraylogAPIError` (Task 2); `GraylogSidecar` (Task 3).
- Produces:
  - `sync_user(user=None)`: same contract as `netbox_vitalqip.dns_sync.sync_user`, but reads `sync_user`.
  - `tracking(user)`: the event_tracking context, copied from vitalqip `_tracking`.
  - `netbox_objects(include_vms: bool = True, filters: dict | None = None) -> list[dict]`
    - Returns obj dicts with the keys `kind, id, name, role, site, tenant, primary_ip, oob_ip`. Device `oob_ip` is the address without its mask; VMs have `None`.
    - Reads Device and VirtualMachine with `select_related("role", "site", "tenant", "primary_ip4")` and `.defer("config_context")`.
    - `filters` holds optional queryset kwargs (`status`, `tenant__slug__in`, `role__slug__in`, `tags__slug`), applied to both models.
    - The sidecar sync calls it with no filters. Coverage (Task 5) passes its filters and applies the excludes in Python.
  - `sync_sidecars(user=None, client=None, log=logger) -> dict`. It returns the counts `{total, running, failing, inactive, stopped, unknown, missing, unmatched, created, status_changed, back}`.
  - `SidecarSyncJob(JobRunner)` with `Meta.name = "Graylog sidecar sync"`.
    - `run()` stores the counts in `self.job.data`.
    - `GraylogAPIError` propagates, so the job shows Errored.
    - It's wrapped with `system_job(interval=sidecar_sync_interval)` when the interval is above 0.

**Behavior to implement in `sync_sidecars`** (the spec's Sync job and Changelog control sections):
- Fetch everything first, so an API error writes nothing.
- Then, in one `transaction.atomic()` + `tracking(user)`:
  1. Upsert by `node_id`.
  2. Match only when the row has no assigned object, or when matching finds a *different* object. Keep a hand-set link when matching returns None.
  3. Change-logged save on create, status change, assignment change, or version change.
  4. `QuerySet.update()` for heartbeat fields.
  5. Apply `missing_transitions`:
     - newly missing → `status="missing"`, `missing_since=now`, change-logged
     - back → `missing_since=None`, status re-derived, change-logged
- Compute `unmatched` as the rows with a null `assigned_object_id`.

- [ ] **Step 1: Implement.**

- [ ] **Step 2: Dry run on dev without writing anything**

```bash
docker restart netbox-dev-netbox-1
docker exec netbox-dev-netbox-1 /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py nbshell -c "
from django.db import transaction
from netbox_graylog.sidecar_sync import sync_sidecars
from netbox_graylog.models import GraylogSidecar
try:
    with transaction.atomic():
        print(sync_sidecars()); print(GraylogSidecar.objects.filter(assigned_object_id__isnull=True).values_list('node_name', flat=True))
        raise RuntimeError('rollback')
except RuntimeError as e: print(e)"
```
Expected:
- counts with `total` equal to Graylog's sidecar count (20 today), `created` 20, `missing` 0
- the unmatched list holds only names that aren't in NetBox
- `rollback` printed
- `GraylogSidecar.objects.count()` afterwards is 0

- [ ] **Step 3: CHECKPOINT: the real first sync.** With the user's OK, run `sync_sidecars()` for real on dev. Then run it again and confirm `created 0, status_changed 0`. Check `/core/changelog/?changed_object_type=netbox_graylog.graylogsidecar`: one create per sidecar, and **no new entries from the second run**.

- [ ] **Step 4: Lint and commit**: `git commit -am "Sidecar sync service and SidecarSyncJob"`

---

### Task 5: Coverage check service + job

**Files:**
- Create: `netbox_graylog/coverage.py`
- Modify: `netbox_graylog/jobs.py`

**Interfaces:**
- Consumes: `logic.time_chunks`, `logic.compute_coverage` (Task 1); `GraylogClient.aggregate_terms` (Task 2); `netbox_objects()` (Task 4); `GraylogSidecar` (Task 3).
- Produces:
  - `coverage_options() -> dict`: the `coverage_*` settings.
  - `run_coverage(client=None, log=logger) -> dict`. It returns `compute_coverage(...)` plus `summary` keys `lookback_hours, excluded, skipped_no_ip, graylog_sources, graylog_remote_ips, failed_chunks: list[str], group_limit_hit: bool`.
  - `CoverageCheckJob(JobRunner)` with `Meta.name = "Graylog coverage check"`. Its result goes in `self.job.data`. It's a system job when `coverage_check_interval` is above 0.

**Behavior:**
- Filters, matching the Windmill script's arguments:
  - Devices, plus VMs when `coverage_include_vms`.
  - Status, tenants (slugs), roles (slugs), tag (slug).
  - Exclude roles by name, case-insensitive. Exclude names after normalizing.
  - Skip objects with no primary IP when `coverage_require_primary_ip`.
- Run each chunk sequentially and log `"{field} {from}→{to}: {n} keys"`.
  - If a chunk raises, append its label to `failed_chunks` and continue.
  - If `graylog_sources` is 0 at the end, raise `RuntimeError("No Graylog sources returned; failed chunks: …")`.
- Sidecar states for each `(kind, id)`: `"missing since YYYY-MM-DD"` when `missing_since` is set; otherwise the status.

- [ ] **Step 1: Implement.**
- [ ] **Step 2: Compare with Windmill** (read-only; `run_coverage` writes nothing):

```bash
docker exec netbox-dev-netbox-1 /opt/netbox/venv/bin/python /opt/netbox/netbox/manage.py nbshell -c "
from netbox_graylog.coverage import run_coverage; r=run_coverage(); print(r['summary'])"
```
Expected: with `include_vms=True` and the same excludes, `checked` and `missing` are within a few of today's Windmill run (`01a2570b-653d-…`: checked 194, missing 143). Differences only come from Voice Gateway now being excluded and from data changes since then. Explain any larger gap before continuing.
- [ ] **Step 3: Lint and commit**: `git commit -am "Coverage check service and CoverageCheckJob"`

---

### Task 6: Sidecar list/detail UI + REST API + navigation

**Files:**
- Create: `netbox_graylog/filtersets.py`
  - `GraylogSidecarFilterSet(NetBoxModelFilterSet)`
  - Fields: `status` (multi), `operating_system`, `sidecar_version`.
  - `assigned` (bool: whether the assigned object is not null), `device_id`, `virtual_machine_id`.
  - `q` searches `node_name`, `ip_address`.
- Create: `netbox_graylog/tables.py`
  - `GraylogSidecarTable(NetBoxTable)`
  - Columns: `node_name` (linkify), `assigned_object` (linkify), `operating_system`, `sidecar_version`, `status` (ChoiceFieldColumn), `collectors` (template: "{running}/{total} running"), `last_seen`, `missing_since`.
  - Default columns: all except `ip_address`.
- Modify: `netbox_graylog/forms.py`
  - Add `GraylogSidecarFilterForm(NetBoxModelFilterSetForm)` mirroring the filterset.
- Modify: `netbox_graylog/views.py`
  - `GraylogSidecarListView(ObjectListView)`, `GraylogSidecarView(ObjectView)`, `GraylogSidecarDeleteView`, `GraylogSidecarBulkDeleteView`.
  - There are no add or edit views; rows come from the sync only.
- Create: `netbox_graylog/templates/netbox_graylog/graylogsidecar.html`
  - Field panel.
  - Collectors table (name, configuration, status badge, message).
  - Link "Open in Graylog" → `{graylog_external_url or graylog_url}/system/sidecars`.
- Create: `netbox_graylog/api/__init__.py`, `api/serializers.py` (`GraylogSidecarSerializer(NetBoxModelSerializer)`, with `assigned_object` as a brief nested serializer), `api/views.py` (`GraylogSidecarViewSet(NetBoxReadOnlyModelViewSet)`), `api/urls.py` (router `sidecars`).
- Modify: `netbox_graylog/urls.py`
  - `sidecars/`, `sidecars/<int:pk>/`, delete routes.
  - Set the PluginConfig `base_url` to `graylog`, giving the REST path `/api/plugins/graylog/sidecars/`.
- Modify: `netbox_graylog/navigation.py`
  - Add a group "Sidecars" with items "Sidecars" (`plugins:netbox_graylog:graylogsidecar_list`, permission `netbox_graylog.view_graylogsidecar`) and "Graylog Jobs" (`plugins:netbox_graylog:jobs`, same permission). Task 8 builds the jobs page.
  - It must work under both `top_level_menu` modes.

- [ ] **Step 1: Implement.** Restart dev.
- [ ] **Step 2: Verify**
  - `curl -s -H "Authorization: Token $NB_DEV_TOKEN" https://netbox-dev.tuce.ohsu.edu/api/plugins/graylog/sidecars/?status=failing | jq .count` returns a number.
  - The list page loads, the status filter works, and the detail page shows a collectors table.
  - If no rows exist yet, run Task 4 Step 3 first.
- [ ] **Step 3: Lint and commit**: `git commit -am "Sidecar list/detail views, filters and read-only REST API"`

---

### Task 7: Device/VM panel + dashboard widget

**Files:**
- Create: `netbox_graylog/template_content.py`
  - `DeviceSidecarPanel` / `VMSidecarPanel(PluginTemplateExtension)` with `models = ["dcim.device"]` and `["virtualization.virtualmachine"]`.
  - `right_page()` looks up `GraylogSidecar` by `assigned_object_type`/`assigned_object_id`. It returns `""` when there's no sidecar or the user lacks `view_graylogsidecar`.
  - Export `template_extensions = [...]`.
- Create: `netbox_graylog/templates/netbox_graylog/inc/sidecar_panel.html`: a card with status badge, version, last seen, missing since, collectors "n/m running", and a link to the detail page.
- Modify: `netbox_graylog/widgets.py`
  - Add `GraylogSidecarWidget` ("Graylog Sidecars").
  - It shows counts per status from `GraylogSidecar.objects.values("status").annotate(n=Count("id"))`. Each count links to the list filtered by status. Failing and missing come first and are highlighted.
- Create: `netbox_graylog/templates/netbox_graylog/widgets/graylog_sidecars.html`

- [ ] **Step 1: Implement.** Restart dev.
- [ ] **Step 2: Verify**
  - Device or VM pages for informreccti2 and AceyusWebA show the card.
  - A device with no sidecar shows no card and no error.
  - The widget can be added to the dashboard and its numbers match the list counts.
- [ ] **Step 3: Lint and commit**: `git commit -am "Sidecar panel on device/VM pages and sidecar dashboard widget"`

---

### Task 8: Graylog Jobs page, run-now buttons, Coverage page

**Files:**
- Modify: `netbox_graylog/views.py`
  - `GraylogJobsView` (GET; permission `netbox_graylog.view_graylogsidecar`). For each of `SidecarSyncJob` and `CoverageCheckJob` it builds:
    - `interval`
    - `next_run`: the pending scheduled `core.Job`, `status="scheduled"`, matched by `name`
    - `last`: the newest Job with that name and a status other than scheduled, with status, started, completed, duration, `data` summary, and error
  - It also builds `recent`: the last 20 Jobs of both names combined.
  - `RunJobNowView` (POST; permission `netbox_graylog.configure_graylog`; URL kwarg `job` in `{"sidecars", "coverage"}`) runs `<Job>.enqueue(user=request.user)`, then messages "queued (job #id)" and redirects to `jobs`.
  - `CoverageView` (GET; permission `netbox_graylog.view_graylogsidecar`)
    - Loads the newest **completed** `CoverageCheckJob` `data`.
    - Applies the GET filters `tab` (`missing`/`unknown`), `role`, `site`, `kind`, `sidecar`, `q` in Python.
    - Renders two tabs, with the run time and summary in the header.
    - With no completed run yet, it shows "No coverage check has run yet" plus the run-now button.
- Create templates: `netbox_graylog/templates/netbox_graylog/jobs.html` and `netbox_graylog/templates/netbox_graylog/coverage.html`.
  - The layout follows the spec's sketch.
  - Errored runs show a red alert with the error text.
  - `jobs.html` adds `<meta http-equiv="refresh" content="5">` only while a job is pending or running.
- Modify: `netbox_graylog/urls.py`: `jobs/`, `jobs/run/<str:job>/`, `coverage/`.
- Modify: `netbox_graylog/navigation.py`: add "Coverage" to the Sidecars group.

- [ ] **Step 1: Implement.** Restart dev.
- [ ] **Step 2: Verify on dev**
  - The jobs page renders with "never run" for both jobs.
  - Clicking run-now on dev queues a job that **stays pending, because dev has no worker**. That's expected; note it in the summary.
  - To check the page with a finished run, look at prod after Task 9, or seed one by running `CoverageCheckJob` synchronously in nbshell: `from netbox_graylog.jobs import CoverageCheckJob; from core.models import Job; j=CoverageCheckJob.enqueue(); CoverageCheckJob(j).handle()`. This only writes a `core.Job` row, which is acceptable on the shared DB.
  - The coverage page then lists the missing servers with sidecar context, filters work, and the "unknown" tab lists sources.
- [ ] **Step 3: Lint and commit**: `git commit -am "Graylog Jobs status page, run-now and Coverage page"`

---

### Task 9: Release prep (**checkpoint before push, tag or prod change**)

**Files:**
- Modify: `pyproject.toml` and `netbox_graylog/__init__.py`: version `1.3.0`, `min_version = "4.7.6"`.
- Modify: `CHANGELOG.md`: a `## [1.3.0] - <date>` entry under "Added", covering the sidecar inventory, coverage check, jobs page, panel, widget and API.
- Modify: `README.md`, adding:
  - the sidecar sync, coverage check, settings table (every new `default_settings` key)
  - the token needs `sidecars:read`
  - "set intervals to 0 on any second instance sharing the database"
  - Keep the existing Support section.
- Modify, after the user's OK, in `~/development/biccapps-docker-compose`:
  - `netbox-dev/configuration/plugins.py`: `sidecar_sync_interval: 0`, `coverage_check_interval: 0`
  - `netbox/configuration/plugins.py`: `sync_user: "wordenj"` and the coverage defaults

- [ ] **Step 1: Run the full tests and lint**

Run: `.venv/bin/pytest -q && .venv/bin/black --check netbox_graylog/ && .venv/bin/isort --check netbox_graylog/ && .venv/bin/flake8 netbox_graylog/`
Expected: all pass, no lint output.

- [ ] **Step 2: Commit**: `git commit -am "Release 1.3.0"`

- [ ] **Step 3: CHECKPOINT.** Ask the user before running `git push`, `git tag v1.3.0 && git push origin v1.3.0` (which triggers the PyPI publish), the plugins.py changes, and the prod recreate.
  - The prod recreate follows `feedback_netbox_skip_superuser.md` (override file; verify `uv pip list` shows `netbox-graylog 1.3.0`).
  - After deploy, verify on prod:
    - Both system jobs are scheduled on the jobs page.
    - The first runs complete.
    - The changelog shows no hourly churn after the second sidecar sync.
