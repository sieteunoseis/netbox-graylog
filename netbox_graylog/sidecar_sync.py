"""Sync Graylog managed sidecars into GraylogSidecar rows.

Change-logged saves only happen on meaningful changes (create, status, assignment,
version, missing/back); per-run heartbeat fields are written with QuerySet.update().
"""

import logging
import uuid
from contextlib import nullcontext

from django.conf import settings
from django.contrib.contenttypes.models import ContentType
from django.db import transaction
from django.test import RequestFactory
from django.utils import timezone

from .graylog_client import GraylogAPIError, GraylogClient
from .logic import index_objects, match_object, missing_transitions, parse_sidecar, resolve_assignment

logger = logging.getLogger(__name__)

CHANGELOG_MESSAGE = "Graylog sidecar sync"
HEARTBEAT_FIELDS = ("node_name", "operating_system", "ip_address", "status_message", "collectors", "last_seen")


def plugin_settings():
    return settings.PLUGINS_CONFIG.get("netbox_graylog", {})


def sync_user(user=None):
    """The user changes are logged as: the one who started the sync, else the `sync_user` setting."""
    if user is not None and getattr(user, "is_authenticated", False):
        return user
    username = plugin_settings().get("sync_user")
    if not username:
        return None
    from users.models import User

    return User.objects.filter(username=username).first()


def tracking(user):
    """event_tracking for `user` (changelog); without a user changes are made but not logged."""
    if user is None:
        logger.warning("No sync_user configured: Graylog sidecar changes are not change-logged")
        return nullcontext()
    from netbox.context_managers import event_tracking

    request = RequestFactory().get("/")
    request.user = user
    request.id = uuid.uuid4()
    return event_tracking(request)


def _addr(ip):
    return str(ip.address.ip) if ip else None


def netbox_objects(include_vms=True, filters=None):
    """Devices (and VMs) as plain dicts: kind, id, name, role, site, tenant, primary_ip, oob_ip."""
    from dcim.models import Device
    from virtualization.models import VirtualMachine

    filters = filters or {}
    out = []
    devices = (
        Device.objects.filter(**filters).select_related("role", "site", "tenant", "primary_ip4", "oob_ip").distinct()
    )
    for d in devices:
        if not d.name:
            continue
        out.append(
            {
                "kind": "device",
                "id": d.pk,
                "name": d.name,
                "role": d.role.name if d.role else "",
                "site": d.site.name if d.site else "",
                "tenant": d.tenant.name if d.tenant else "",
                "primary_ip": _addr(d.primary_ip4),
                "oob_ip": _addr(d.oob_ip),
            }
        )
    if include_vms:
        vms = (
            VirtualMachine.objects.filter(**filters).select_related("role", "site", "tenant", "primary_ip4").distinct()
        )
        for v in vms:
            if not v.name:
                continue
            out.append(
                {
                    "kind": "vm",
                    "id": v.pk,
                    "name": v.name,
                    "role": v.role.name if v.role else "",
                    "site": v.site.name if v.site else "",
                    "tenant": v.tenant.name if v.tenant else "",
                    "primary_ip": _addr(v.primary_ip4),
                    "oob_ip": None,
                }
            )
    return out


def _content_types():
    from dcim.models import Device
    from virtualization.models import VirtualMachine

    return {
        "device": ContentType.objects.get_for_model(Device),
        "vm": ContentType.objects.get_for_model(VirtualMachine),
    }


def _save(obj):
    obj._changelog_message = CHANGELOG_MESSAGE
    obj.full_clean()
    obj.save()


def sync_sidecars(user=None, client=None, log=logger):
    """Fetch Graylog's sidecars and upsert GraylogSidecar rows. Returns counts; raises GraylogAPIError."""
    from .models import GraylogSidecar

    client = client or GraylogClient()
    errors = []

    # Fetch everything before writing, so an API failure writes nothing.
    rows = client.get_sidecars()
    try:
        collector_names = client.get_collector_names()
    except GraylogAPIError as e:
        errors.append(f"collector names: {e}")
        collector_names = {}
    try:
        config_names = client.get_configuration_names()
    except GraylogAPIError as e:
        errors.append(f"configuration names: {e}")
        config_names = {}
    parsed = {p["node_id"]: p for p in (parse_sidecar(r, collector_names, config_names) for r in rows) if p["node_id"]}
    log.info(f"Graylog returned {len(parsed)} sidecars")

    objs = netbox_objects()
    live = {(o["kind"], o["id"]) for o in objs}
    by_name, by_ip = index_objects(objs)
    cts = _content_types()
    ct_kind = {ct.pk: kind for kind, ct in cts.items()}
    now = timezone.now()
    counts = {
        "created": 0,
        "status_changed": 0,
        "back": 0,
        "reassigned": 0,
        "cleared": 0,
        "kept_unmatched": 0,
        "newly_missing": 0,
    }

    with transaction.atomic(), tracking(sync_user(user)):
        existing = {s.node_id: s for s in GraylogSidecar.objects.all()}
        newly_missing, back = missing_transitions(
            {nid: s.missing_since is not None for nid, s in existing.items()}, set(parsed)
        )

        for node_id, p in parsed.items():
            match = match_object(p["node_name"], p["ip_address"] or None, by_name, by_ip)
            obj = existing.get(node_id)
            if obj is None:
                obj = GraylogSidecar(
                    node_id=node_id,
                    node_name=p["node_name"],
                    operating_system=p["operating_system"],
                    ip_address=p["ip_address"],
                    sidecar_version=p["sidecar_version"],
                    status=p["status"],
                    status_message=p["status_message"][:500],
                    collectors=p["collectors"],
                    first_seen=now,
                    last_seen=p["last_seen"],
                    last_synced=now,
                )
                if match:
                    obj.assigned_object_type = cts[match[0]]
                    obj.assigned_object_id = match[1]
                _save(obj)
                counts["created"] += 1
                log.info(f"Created sidecar {obj.node_name} ({p['status']})")
                continue

            current = (
                (ct_kind.get(obj.assigned_object_type_id), obj.assigned_object_id)
                if obj.assigned_object_id is not None
                else None
            )
            new_assignment, assign_change = resolve_assignment(
                current, match, current_exists=current is not None and current in live
            )
            if assign_change == "kept":
                counts["kept_unmatched"] += 1
            reassign = assign_change in ("reassigned", "cleared")
            status_changed = obj.status != p["status"]
            version_changed = obj.sidecar_version != p["sidecar_version"]
            is_back = node_id in back

            if reassign or status_changed or version_changed or is_back:
                obj.snapshot()
                if reassign:
                    obj.assigned_object_type = cts[new_assignment[0]] if new_assignment else None
                    obj.assigned_object_id = new_assignment[1] if new_assignment else None
                    counts[assign_change] += 1
                    log.info(f"{obj.node_name}: assignment {current} -> {new_assignment} ({assign_change})")
                if status_changed:
                    log.info(f"{obj.node_name}: {obj.status} -> {p['status']}")
                    counts["status_changed"] += 1
                if is_back:
                    obj.missing_since = None
                    counts["back"] += 1
                    log.info(f"{obj.node_name} is back")
                obj.status = p["status"]
                obj.sidecar_version = p["sidecar_version"]
                _save(obj)

            heartbeat = {f: p[f] for f in HEARTBEAT_FIELDS}
            heartbeat["status_message"] = heartbeat["status_message"][:500]
            GraylogSidecar.objects.filter(pk=obj.pk).update(last_synced=now, **heartbeat)

        for node_id in newly_missing:
            obj = existing[node_id]
            obj.snapshot()
            obj.status = "missing"
            obj.missing_since = now
            _save(obj)
            counts["newly_missing"] += 1
            log.warning(f"{obj.node_name} is no longer listed by Graylog: marked missing")

    status_counts = {s: 0 for s in ("running", "failing", "inactive", "stopped", "unknown", "missing")}
    for status in GraylogSidecar.objects.values_list("status", flat=True):
        status_counts[status] = status_counts.get(status, 0) + 1
    result = {
        "total": sum(status_counts.values()),
        "seen": len(parsed),
        **status_counts,
        "unmatched": GraylogSidecar.objects.filter(assigned_object_id__isnull=True).count(),
        **counts,
        "errors": errors,
    }
    log.info(f"Sidecar sync done: {result}")
    return result
