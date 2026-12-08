"""Graylog coverage check: NetBox devices/VMs that are silent in Graylog, and Graylog sources unknown to NetBox.

Native port of the Windmill script f/GRAYLOG/graylog_netbox_device_diff. Read-only.
"""

import logging
from datetime import timedelta

from django.utils import timezone

from .graylog_client import GraylogClient
from .logic import compute_coverage, normalize_name, time_chunks
from .sidecar_sync import netbox_objects, plugin_settings

logger = logging.getLogger(__name__)

GROUP_LIMIT = 10000
CHUNK_HOURS = 24


def coverage_options():
    """The coverage_* plugin settings."""
    cfg = plugin_settings()
    return {
        "lookback_hours": float(cfg.get("coverage_lookback_hours", 12) or 12),
        "remote_ip_lookback_hours": float(cfg.get("coverage_remote_ip_lookback_hours", 24) or 0),
        "include_vms": bool(cfg.get("coverage_include_vms", True)),
        "require_primary_ip": bool(cfg.get("coverage_require_primary_ip", True)),
        "status": cfg.get("coverage_status", "active") or "",
        "tenants": list(cfg.get("coverage_tenants", ["ohsu"]) or []),
        "roles": list(cfg.get("coverage_roles", []) or []),
        "tag": cfg.get("coverage_tag", "") or "",
        "exclude_roles": list(cfg.get("coverage_exclude_roles", []) or []),
        "exclude_names": list(cfg.get("coverage_exclude_names", []) or []),
    }


def _filters(opts):
    filters = {}
    if opts["status"]:
        filters["status"] = opts["status"]
    if opts["tenants"]:
        filters["tenant__slug__in"] = opts["tenants"]
    if opts["roles"]:
        filters["role__slug__in"] = opts["roles"]
    if opts["tag"]:
        filters["tags__slug"] = opts["tag"]
    return filters


def _terms(client, field, hours, failed_chunks, log):
    """Sequential 24h chunks merged into {value: count}; returns (counts, group_limit_hit)."""
    out, limit_hit = {}, False
    end = timezone.now()
    for frm, to in time_chunks(end - timedelta(hours=hours), end, CHUNK_HOURS):
        label = f"{field} {frm:%Y-%m-%d %H:%M}→{to:%Y-%m-%d %H:%M}"
        try:
            chunk = client.aggregate_terms(field, frm, to, limit=GROUP_LIMIT)
        except Exception as e:  # one failed chunk must not sink the whole check
            failed_chunks.append(label)
            log.warning(f"{label} failed: {e}")
            continue
        if len(chunk) >= GROUP_LIMIT:
            limit_hit = True
            log.warning(f"{label} hit the group limit {GROUP_LIMIT}; results may be truncated")
        for k, v in chunk.items():
            out[k] = out.get(k, 0) + v
        log.info(f"{label}: {len(chunk)} keys")
    return out, limit_hit


def sidecar_states():
    """(kind, id) -> 'missing since YYYY-MM-DD' or the sidecar status."""
    from .models import GraylogSidecar

    kinds = {("dcim", "device"): "device", ("virtualization", "virtualmachine"): "vm"}
    states = {}
    rows = GraylogSidecar.objects.filter(assigned_object_id__isnull=False).select_related("assigned_object_type")
    for s in rows:
        kind = kinds.get((s.assigned_object_type.app_label, s.assigned_object_type.model))
        if not kind:
            continue
        states[(kind, s.assigned_object_id)] = (
            f"missing since {s.missing_since:%Y-%m-%d}" if s.missing_since else s.status
        )
    return states


def run_coverage(client=None, log=logger):
    """Run the coverage check and return the result dict (stored in the job's data)."""
    client = client or GraylogClient()
    opts = coverage_options()
    failed_chunks = []

    sources, hit1 = _terms(client, "source", opts["lookback_hours"], failed_chunks, log)
    remote_ips, hit2 = {}, False
    if opts["remote_ip_lookback_hours"] > 0:
        remote_ips, hit2 = _terms(client, "gl2_remote_ip", opts["remote_ip_lookback_hours"], failed_chunks, log)
    if not sources:
        raise RuntimeError(f"No Graylog sources returned; failed chunks: {', '.join(failed_chunks) or 'none'}")

    known = netbox_objects(include_vms=opts["include_vms"], filters=_filters(opts))
    ex_roles = {r.lower() for r in opts["exclude_roles"]}
    ex_names = {normalize_name(n) for n in opts["exclude_names"]}
    objs = [o for o in known if o["role"].lower() not in ex_roles and normalize_name(o["name"]) not in ex_names]
    excluded = len(known) - len(objs)
    skipped_no_ip = 0
    if opts["require_primary_ip"]:
        skipped_no_ip = sum(1 for o in objs if not o["primary_ip"])
        objs = [o for o in objs if o["primary_ip"]]
    log.info(
        f"Graylog: {len(sources)} sources, {len(remote_ips)} remote IPs; "
        f"NetBox: {len(objs)} checked ({excluded} excluded, {skipped_no_ip} without primary IP)"
    )

    result = compute_coverage(sources, remote_ips, objs, sidecar_states(), known_objs=known)
    result["summary"].update(
        {
            "lookback_hours": opts["lookback_hours"],
            "excluded": excluded,
            "skipped_no_ip": skipped_no_ip,
            "graylog_sources": len(sources),
            "graylog_remote_ips": len(remote_ips),
            "failed_chunks": failed_chunks,
            "group_limit_hit": hit1 or hit2,
        }
    )
    log.info(f"Coverage check done: {result['summary']}")
    return result
