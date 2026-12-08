"""
Views for NetBox Graylog Plugin

Registers custom tabs on Device and VirtualMachine detail views.
Provides settings configuration UI.
"""

from dcim.models import Device
from django.conf import settings
from django.contrib import messages
from django.contrib.auth.mixins import LoginRequiredMixin, PermissionRequiredMixin
from django.http import HttpResponse, JsonResponse
from django.shortcuts import render
from django.template.loader import render_to_string
from django.utils import timezone
from django.views import View
from netbox.views import generic
from utilities.views import ViewTab, register_model_view
from virtualization.models import VirtualMachine

from .forms import GraylogSettingsForm
from .graylog_client import get_client
from .logic import job_in_flight

# Tab order on object pages; override with PLUGINS_CONFIG["netbox_graylog"]["tab_weight"]
TAB_WEIGHT = settings.PLUGINS_CONFIG.get("netbox_graylog", {}).get("tab_weight", 9004)

# Check if netbox_endpoints plugin is installed
try:
    from netbox_endpoints.models import Endpoint

    ENDPOINTS_PLUGIN_INSTALLED = True
except ImportError:
    ENDPOINTS_PLUGIN_INSTALLED = False


@register_model_view(Device, name="graylog_logs", path="logs")
class DeviceGraylogLogsView(generic.ObjectView):
    """Display Graylog logs for a Device with async loading."""

    queryset = Device.objects.all()
    template_name = "netbox_graylog/device_logs_tab.html"

    tab = ViewTab(
        label="Graylog",
        weight=TAB_WEIGHT,
        permission="dcim.view_device",
        hide_if_empty=False,
    )

    def get(self, request, pk):
        """Render initial tab with loading spinner - content loads via htmx."""
        device = Device.objects.get(pk=pk)

        # Pass time_range for htmx URL construction
        time_range = request.GET.get("range", "")

        return render(
            request,
            self.template_name,
            {
                "object": device,
                "tab": self.tab,
                "loading": True,
                "time_range_param": time_range,
            },
        )


class DeviceGraylogContentView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """HTMX endpoint that returns Graylog content for async loading."""

    permission_required = "dcim.view_device"

    def get(self, request, pk):
        """Fetch Graylog logs and return HTML content."""
        device = Device.objects.get(pk=pk)

        # Get time range from query params (default to config value)
        time_range = request.GET.get("range", None)
        if time_range:
            try:
                time_range = int(time_range)
            except ValueError:
                time_range = None

        # Fetch logs from Graylog
        client = get_client()
        config = settings.PLUGINS_CONFIG.get("netbox_graylog", {})

        if time_range:
            # Build query with wildcard (Graylog wildcards are case-insensitive)
            # Use VC name for virtual chassis members (original hostname)
            hostname = device.virtual_chassis.name if device.virtual_chassis else device.name
            query = f"source:{hostname}*"
            logs_data = client.search_logs(query, time_range=time_range)
            logs_data["search_type"] = "hostname"
        else:
            logs_data = client.get_logs_for_device(device)

        # Get external Graylog URL for browser links
        graylog_base_url = config.get("graylog_external_url", config.get("graylog_url", "")).rstrip("/")

        # Transform logs to rename _id to message_id (Django templates can't access underscore-prefixed attrs)
        logs = []
        for log in logs_data.get("messages", []):
            transformed = {
                "index": log.get("index", ""),
                "message": {
                    **log.get("message", {}),
                    "message_id": log.get("message", {}).get("_id", ""),
                },
            }
            logs.append(transformed)

        return HttpResponse(
            render_to_string(
                "netbox_graylog/logs_tab_content.html",
                {
                    "object": device,
                    "logs": logs,
                    "error": logs_data.get("error"),
                    "total_results": logs_data.get("total_results", 0),
                    "query": logs_data.get("query", ""),
                    "time_range": logs_data.get("time_range", 3600),
                    "search_type": logs_data.get("search_type", "hostname"),
                    "graylog_base_url": graylog_base_url,
                },
                request=request,
            )
        )


@register_model_view(VirtualMachine, name="graylog_logs", path="logs")
class VirtualMachineGraylogLogsView(generic.ObjectView):
    """Display Graylog logs for a VirtualMachine with async loading."""

    queryset = VirtualMachine.objects.all()
    template_name = "netbox_graylog/vm_logs_tab.html"

    tab = ViewTab(
        label="Graylog",
        weight=TAB_WEIGHT,
        permission="virtualization.view_virtualmachine",
        hide_if_empty=False,
    )

    def get(self, request, pk):
        """Render initial tab with loading spinner - content loads via htmx."""
        vm = VirtualMachine.objects.get(pk=pk)

        # Pass time_range for htmx URL construction
        time_range = request.GET.get("range", "")

        return render(
            request,
            self.template_name,
            {
                "object": vm,
                "tab": self.tab,
                "loading": True,
                "time_range_param": time_range,
            },
        )


class VMGraylogContentView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """HTMX endpoint that returns Graylog content for VM async loading."""

    permission_required = "virtualization.view_virtualmachine"

    def get(self, request, pk):
        """Fetch Graylog logs and return HTML content."""
        vm = VirtualMachine.objects.get(pk=pk)

        # Get time range from query params
        time_range = request.GET.get("range", None)
        if time_range:
            try:
                time_range = int(time_range)
            except ValueError:
                time_range = None

        # Fetch logs from Graylog
        client = get_client()
        config = settings.PLUGINS_CONFIG.get("netbox_graylog", {})

        if time_range:
            # Build query with wildcard (Graylog wildcards are case-insensitive)
            hostname = vm.name
            query = f"source:{hostname}*"
            logs_data = client.search_logs(query, time_range=time_range)
            logs_data["search_type"] = "hostname"
        else:
            logs_data = client.get_logs_for_vm(vm)

        # Get external Graylog URL for browser links
        graylog_base_url = config.get("graylog_external_url", config.get("graylog_url", "")).rstrip("/")

        # Transform logs to rename _id to message_id (Django templates can't access underscore-prefixed attrs)
        logs = []
        for log in logs_data.get("messages", []):
            transformed = {
                "index": log.get("index", ""),
                "message": {
                    **log.get("message", {}),
                    "message_id": log.get("message", {}).get("_id", ""),
                },
            }
            logs.append(transformed)

        return HttpResponse(
            render_to_string(
                "netbox_graylog/logs_tab_content.html",
                {
                    "object": vm,
                    "logs": logs,
                    "error": logs_data.get("error"),
                    "total_results": logs_data.get("total_results", 0),
                    "query": logs_data.get("query", ""),
                    "time_range": logs_data.get("time_range", 3600),
                    "search_type": logs_data.get("search_type", "hostname"),
                    "graylog_base_url": graylog_base_url,
                },
                request=request,
            )
        )


class GraylogSettingsView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """View for configuring Graylog plugin settings."""

    permission_required = "netbox_graylog.configure_graylog"
    template_name = "netbox_graylog/settings.html"

    def get_current_config(self):
        """Get current plugin configuration."""
        return settings.PLUGINS_CONFIG.get("netbox_graylog", {})

    def get(self, request):
        """Display the settings form."""
        config = self.get_current_config()
        form = GraylogSettingsForm(initial=config)

        return render(
            request,
            self.template_name,
            {
                "form": form,
                "config": config,
            },
        )

    def post(self, request):
        """Handle settings form submission."""
        form = GraylogSettingsForm(request.POST)

        if form.is_valid():
            # Note: Settings are read-only at runtime in NetBox
            # Users must update configuration.py manually
            # This view shows current settings and validates test connections
            messages.warning(
                request,
                "Settings must be configured in NetBox's configuration.py file. "
                "See the README for configuration instructions.",
            )
        else:
            messages.error(request, "Invalid settings provided.")

        return render(
            request,
            self.template_name,
            {
                "form": form,
                "config": self.get_current_config(),
            },
        )


class TestConnectionView(View):
    """Test connection to Graylog API."""

    def post(self, request):
        """Test the Graylog connection and return result."""
        client = get_client()

        # Try a simple search to verify connectivity
        result = client.search_logs("*", time_range=60, limit=1)

        if result.get("error"):
            return JsonResponse(
                {
                    "success": False,
                    "error": result["error"],
                },
                status=400,
            )

        return JsonResponse(
            {
                "success": True,
                "message": f"Connected successfully. Found {result.get('total_results', 0)} messages in last minute.",
            }
        )


# Endpoint views - only available if netbox_endpoints is installed
if ENDPOINTS_PLUGIN_INSTALLED:

    class EndpointGraylogContentView(LoginRequiredMixin, PermissionRequiredMixin, View):
        """HTMX endpoint that returns Graylog content for Endpoint async loading."""

        permission_required = "netbox_endpoints.view_endpoint"

        def get(self, request, pk):
            """Fetch Graylog logs and return HTML content."""
            endpoint = Endpoint.objects.get(pk=pk)

            # Get time range from query params
            time_range = request.GET.get("range", None)
            if time_range:
                try:
                    time_range = int(time_range)
                except ValueError:
                    time_range = None

            # Fetch logs from Graylog
            client = get_client()
            config = settings.PLUGINS_CONFIG.get("netbox_graylog", {})

            # For endpoints, search by name or MAC address
            search_term = endpoint.name if endpoint.name else str(endpoint.mac_address)

            if time_range:
                query = f"source:{search_term}*"
                logs_data = client.search_logs(query, time_range=time_range)
                logs_data["search_type"] = "name"
            else:
                # Default search by endpoint name/MAC
                query = f"source:{search_term}*"
                default_time_range = config.get("time_range", 3600)
                logs_data = client.search_logs(query, time_range=default_time_range)
                logs_data["search_type"] = "name"

            # Get external Graylog URL for browser links
            graylog_base_url = config.get("graylog_external_url", config.get("graylog_url", "")).rstrip("/")

            # Transform logs to rename _id to message_id
            logs = []
            for log in logs_data.get("messages", []):
                transformed = {
                    "index": log.get("index", ""),
                    "message": {
                        **log.get("message", {}),
                        "message_id": log.get("message", {}).get("_id", ""),
                    },
                }
                logs.append(transformed)

            return HttpResponse(
                render_to_string(
                    "netbox_graylog/logs_tab_content.html",
                    {
                        "object": endpoint,
                        "logs": logs,
                        "error": logs_data.get("error"),
                        "total_results": logs_data.get("total_results", 0),
                        "query": logs_data.get("query", ""),
                        "time_range": logs_data.get("time_range", 3600),
                        "search_type": logs_data.get("search_type", "name"),
                        "graylog_base_url": graylog_base_url,
                    },
                    request=request,
                )
            )


# --- Graylog Jobs page, run-now, Coverage page --------------------------------

JOB_KEYS = ("sidecars", "coverage")


def _job_classes():
    from .jobs import COVERAGE_CHECK_INTERVAL, SIDECAR_SYNC_INTERVAL, CoverageCheckJob, SidecarSyncJob

    return {
        "sidecars": (SidecarSyncJob, SIDECAR_SYNC_INTERVAL, "Sync now"),
        "coverage": (CoverageCheckJob, COVERAGE_CHECK_INTERVAL, "Run check now"),
    }


def _summary_text(key, data):
    """One-line summary of a job's stored data."""
    if not isinstance(data, dict):
        return ""
    if key == "sidecars":
        parts = [f"{data.get('total', 0)} sidecars"]
        parts += [f"{data[s]} {s}" for s in ("running", "failing", "inactive", "stopped", "missing") if data.get(s)]
        parts.append(f"{data.get('unmatched', 0)} unmatched")
        return " · ".join(parts)
    s = data.get("summary") or {}
    text = (
        f"{s.get('checked', 0)} checked · {s.get('missing', 0)} missing · {s.get('unknown_sources', 0)} unknown sources"
    )
    if s.get("failed_chunks"):
        text += f" · {len(s['failed_chunks'])} failed chunk(s)"
    return text


class GraylogJobsView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Status of the sidecar sync and coverage check jobs, with run-now buttons."""

    permission_required = "netbox_graylog.view_graylogsidecar"

    def get(self, request):
        from core.choices import JobStatusChoices
        from core.models import Job

        blocks, names, active = [], {}, False
        for key, (job_cls, interval, button) in _job_classes().items():
            name = job_cls.name
            names[name] = key
            jobs = Job.objects.filter(name=name, object_id__isnull=True)
            last = jobs.exclude(status=JobStatusChoices.STATUS_SCHEDULED).order_by("-created").first()
            now = timezone.now()
            in_flight = any(
                job_in_flight(j.status, j.created, now)
                for j in jobs.filter(status__in=(JobStatusChoices.STATUS_PENDING, JobStatusChoices.STATUS_RUNNING))
            )
            active = active or in_flight
            blocks.append(
                {
                    "key": key,
                    "name": name,
                    "interval": interval,
                    "button": button,
                    "next_run": jobs.filter(status=JobStatusChoices.STATUS_SCHEDULED).order_by("scheduled").first(),
                    "last": last,
                    "summary": _summary_text(key, last.data) if last else "",
                    "errors": (last.data or {}).get("errors") if last and isinstance(last.data, dict) else None,
                    "in_flight": in_flight,
                }
            )
        recent = list(
            Job.objects.filter(name__in=names, object_id__isnull=True)
            .exclude(status=JobStatusChoices.STATUS_SCHEDULED)
            .order_by("-created")[:20]
        )
        for job in recent:
            job.summary = job.error or _summary_text(names[job.name], job.data)
        return render(
            request,
            "netbox_graylog/jobs.html",
            {
                "blocks": blocks,
                "recent": recent,
                "auto_refresh": active,
                "can_run": request.user.has_perm("netbox_graylog.configure_graylog"),
            },
        )


class RunJobNowView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """POST: enqueue a sidecar sync or coverage check now."""

    permission_required = "netbox_graylog.configure_graylog"

    def post(self, request, job):
        from core.choices import JobStatusChoices
        from core.models import Job
        from django.shortcuts import redirect

        if job not in JOB_KEYS:
            messages.error(request, f"Unknown job: {job}")
            return redirect("plugins:netbox_graylog:jobs")
        job_cls = _job_classes()[job][0]
        now = timezone.now()
        queued = next(
            (
                j
                for j in Job.objects.filter(
                    name=job_cls.name,
                    object_id__isnull=True,
                    status__in=(JobStatusChoices.STATUS_PENDING, JobStatusChoices.STATUS_RUNNING),
                ).order_by("-created")
                if job_in_flight(j.status, j.created, now)
            ),
            None,
        )
        if queued:
            messages.info(request, f"{job_cls.name} is already {queued.status} (job #{queued.pk}).")
        else:
            new = job_cls.enqueue(user=request.user)
            messages.success(request, f"{job_cls.name} queued (job #{new.pk}).")
        return redirect("plugins:netbox_graylog:jobs")


class CoverageView(LoginRequiredMixin, PermissionRequiredMixin, View):
    """Latest completed coverage check: NetBox objects silent in Graylog, and Graylog sources unknown to NetBox."""

    permission_required = "netbox_graylog.view_graylogsidecar"

    def get(self, request):
        from core.choices import JobStatusChoices
        from core.models import Job

        from .jobs import CoverageCheckJob

        run = (
            Job.objects.filter(
                name=CoverageCheckJob.name, object_id__isnull=True, status=JobStatusChoices.STATUS_COMPLETED
            )
            .order_by("-completed")
            .first()
        )
        data = run.data if run and isinstance(run.data, dict) else {}
        f = {k: request.GET.get(k, "").strip() for k in ("role", "site", "kind", "sidecar", "q")}
        tab = "unknown" if request.GET.get("tab") == "unknown" else "missing"

        missing = data.get("missing") or []
        roles = sorted({m.get("role") or "" for m in missing} - {""})
        sites = sorted({m.get("site") or "" for m in missing} - {""})
        q = f["q"].lower()
        rows = [
            m
            for m in missing
            if (not f["role"] or m.get("role") == f["role"])
            and (not f["site"] or m.get("site") == f["site"])
            and (not f["kind"] or m.get("kind") == f["kind"])
            and (not f["sidecar"] or (m.get("sidecar") or "none").startswith(f["sidecar"]))
            and (not q or q in (m.get("name") or "").lower() or q in (m.get("primary_ip") or ""))
        ]
        unknown = [u for u in data.get("unknown_sources") or [] if not q or q in u["source"].lower()]
        return render(
            request,
            "netbox_graylog/coverage.html",
            {
                "run": run,
                "summary": data.get("summary") or {},
                "tab": tab,
                "rows": rows,
                "unknown": unknown,
                "filters": f,
                "roles": roles,
                "sites": sites,
                "sidecar_choices": ("none", "running", "failing", "inactive", "stopped", "unknown", "missing"),
                "can_run": request.user.has_perm("netbox_graylog.configure_graylog"),
            },
        )
