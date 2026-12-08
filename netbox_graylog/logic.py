"""Pure sidecar/coverage logic, free of Django and NetBox imports.

Tests load this file directly by path, so it must not use relative imports.
"""

import re
from datetime import datetime, timedelta

_IP_RE = re.compile(r"^\d+\.\d+\.\d+\.\d+$")

STATUS_CODES = {0: "running", 1: "unknown", 2: "failing", 3: "stopped"}


def is_ip(s):
    """True for a dotted IPv4 string."""
    return bool(_IP_RE.match(s or ""))


def normalize_name(raw):
    """Lowercase and trim; keep IPs whole, otherwise drop the domain."""
    s = (raw or "").strip().lower()
    if is_ip(s):
        return s
    return s.split(".")[0]


def derive_status(active, status_code):
    """Sidecar status from Graylog's active flag and node status code."""
    if not active:
        return "inactive"
    return STATUS_CODES.get(status_code, "unknown")


def _parse_ts(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(str(value).replace("Z", "+00:00"))
    except ValueError:
        return None


def parse_sidecar(row, collector_names, config_names):
    """Flatten one /api/sidecars/all row into model field values."""
    details = row.get("node_details") or {}
    status = details.get("status") or {}
    config_by_collector = {
        a.get("collector_id"): a.get("configuration_id") for a in (row.get("assignments") or []) if a
    }
    collectors = []
    for c in status.get("collectors") or []:
        cid = c.get("collector_id") or ""
        cfg_id = config_by_collector.get(cid)
        collectors.append(
            {
                "collector_id": cid,
                "name": collector_names.get(cid) or cid,
                "configuration": config_names.get(cfg_id) or cfg_id or "",
                "status": STATUS_CODES.get(c.get("status"), "unknown"),
                "message": c.get("message") or "",
            }
        )
    return {
        "node_id": row.get("node_id"),
        "node_name": row.get("node_name") or "",
        "operating_system": details.get("operating_system") or "",
        "ip_address": details.get("ip") or "",
        "sidecar_version": row.get("sidecar_version") or "",
        "active": bool(row.get("active")),
        "status": derive_status(bool(row.get("active")), status.get("status")),
        "status_message": status.get("message") or "",
        "last_seen": _parse_ts(row.get("last_seen")),
        "collectors": collectors,
    }


def index_objects(objs):
    """Return (by_name, by_ip) lookups of (kind, id); a device wins a name tie with a VM."""
    by_name, by_ip = {}, {}
    for obj in objs:
        key = (obj["kind"], obj["id"])
        n = normalize_name(obj.get("name"))
        if n and (n not in by_name or (obj["kind"] == "device" and by_name[n][0] != "device")):
            by_name[n] = key
        ip = obj.get("primary_ip")
        if ip and (ip not in by_ip or (obj["kind"] == "device" and by_ip[ip][0] != "device")):
            by_ip[ip] = key
    return by_name, by_ip


def match_object(node_name, ip, by_name, by_ip):
    """Match a sidecar to (kind, id) by normalized name, then by primary IP."""
    hit = by_name.get(normalize_name(node_name))
    if hit:
        return hit
    if ip:
        return by_ip.get(ip)
    return None


def missing_transitions(stored, seen):
    """stored: node_id -> currently missing. Return (newly_missing, back)."""
    newly_missing = {nid for nid, missing in stored.items() if not missing and nid not in seen}
    back = {nid for nid, missing in stored.items() if missing and nid in seen}
    return newly_missing, back


def time_chunks(start, end, hours=24):
    """Split [start, end] into absolute chunks, newest first, last clipped to start."""
    chunks = []
    step = timedelta(hours=hours)
    to = end
    while to > start:
        frm = max(start, to - step)
        chunks.append((frm, to))
        to = frm
    return chunks


def compute_coverage(sources, remote_ips, objs, sidecar_states, known_objs=None):
    """Port of the Windmill graylog_netbox_device_diff matching.

    sources / remote_ips: Graylog term -> message count.
    objs: NetBox objects to check (already filtered).
    sidecar_states: (kind, id) -> sidecar state text.
    known_objs: objects that count as known for the reverse pass (default objs).
    """
    gl_names, gl_ips = {}, {}
    for src, count in sources.items():
        n = normalize_name(src)
        target = gl_ips if is_ip(n) else gl_names
        target[n] = {"source": src, "count": count}
    for ip, count in remote_ips.items():
        gl_ips.setdefault(ip, {"source": f"gl2_remote_ip:{ip}", "count": count})
    gl_name_list = list(gl_names)

    matched_sources = set()
    matched_by = {"name": 0, "suffix": 0, "ip": 0}
    missing = []
    for obj in objs:
        n = normalize_name(obj.get("name"))
        hit = gl_names.get(n)
        if hit:
            matched_by["name"] += 1
        else:
            prefixed = next((g for g in gl_name_list if g.startswith(n + "-")), None)
            if prefixed:
                hit = gl_names[prefixed]
                matched_by["suffix"] += 1
        if not hit and obj.get("primary_ip"):
            hit = gl_ips.get(obj["primary_ip"])
            if hit:
                matched_by["ip"] += 1
        if hit:
            matched_sources.add(hit["source"])
            continue
        missing.append(dict(obj, sidecar=sidecar_states.get((obj["kind"], obj["id"]), "none")))
    missing.sort(key=lambda m: ((m.get("role") or "").lower(), (m.get("name") or "").lower()))

    known = objs if known_objs is None else known_objs
    nb_names = {normalize_name(o.get("name")) for o in known}
    nb_ips = {ip for o in known for ip in (o.get("primary_ip"), o.get("oob_ip")) if ip}
    unknown = []
    for src, count in sources.items():
        if src in matched_sources:
            continue
        n = normalize_name(src)
        if is_ip(n):
            if n in nb_ips:
                continue
        elif n in nb_names or any(n.startswith(nb + "-") for nb in nb_names):
            continue
        unknown.append({"source": src, "messages": count})
    unknown.sort(key=lambda u: -u["messages"])

    return {
        "summary": {
            "checked": len(objs),
            "matched_by": matched_by,
            "missing": len(missing),
            "unknown_sources": len(unknown),
        },
        "missing": missing,
        "unknown_sources": unknown,
    }


IN_FLIGHT_STATUSES = ("pending", "running")
STALE_JOB_AGE = timedelta(minutes=10)  # 2x NetBox's default RQ job timeout (300s)


def job_in_flight(status, created, now, max_age=STALE_JOB_AGE):
    """A pending/running job counts as in flight only while younger than max_age (dead workers leave it stuck)."""
    return status in IN_FLIGHT_STATUSES and created is not None and now - created < max_age


def resolve_assignment(current, match, current_exists):
    """Decide a sidecar's (kind, id) assignment. Returns (new, change) with change in
    None / "reassigned" / "cleared" / "kept" (live assignment kept although matching found nothing)."""
    if match is not None:
        return match, (None if match == current else "reassigned")
    if current is None:
        return None, None
    if not current_exists:
        return None, "cleared"
    return current, "kept"
