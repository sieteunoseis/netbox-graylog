"""List, detail and delete views of Graylog sidecars (rows come from the sync only: no add/edit)."""

from django.conf import settings
from netbox.object_actions import BulkDelete, BulkExport, DeleteObject
from netbox.views import generic
from utilities.views import register_model_view

from . import filtersets, forms, tables
from .models import GraylogSidecar


def graylog_sidecars_url():
    cfg = settings.PLUGINS_CONFIG.get("netbox_graylog", {})
    base = cfg.get("graylog_external_url") or cfg.get("graylog_url") or ""
    return f"{base.rstrip('/')}/system/sidecars" if base else ""


@register_model_view(GraylogSidecar, "list", path="", detail=False)
class GraylogSidecarListView(generic.ObjectListView):
    queryset = GraylogSidecar.objects.prefetch_related("assigned_object", "tags")
    table = tables.GraylogSidecarTable
    filterset = filtersets.GraylogSidecarFilterSet
    filterset_form = forms.GraylogSidecarFilterForm
    template_name = "netbox_graylog/graylogsidecar_list.html"
    actions = (BulkExport, BulkDelete)  # no Add/Import/Edit: rows come from the Graylog sync

    def get_extra_context(self, request):
        from .jobs import SidecarSyncJob

        return {"last_sync": SidecarSyncJob.get_jobs().order_by("-created").first()}


@register_model_view(GraylogSidecar)
class GraylogSidecarView(generic.ObjectView):
    queryset = GraylogSidecar.objects.all()
    actions = (DeleteObject,)  # no edit/clone: rows come from the sync

    def get_extra_context(self, request, instance):
        return {"graylog_sidecars_url": graylog_sidecars_url()}


@register_model_view(GraylogSidecar, "delete")
class GraylogSidecarDeleteView(generic.ObjectDeleteView):
    queryset = GraylogSidecar.objects.all()


@register_model_view(GraylogSidecar, "bulk_delete", path="delete", detail=False)
class GraylogSidecarBulkDeleteView(generic.BulkDeleteView):
    queryset = GraylogSidecar.objects.all()
    filterset = filtersets.GraylogSidecarFilterSet
    table = tables.GraylogSidecarTable
