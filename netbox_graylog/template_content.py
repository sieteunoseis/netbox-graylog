"""Sidecar card on Device and VirtualMachine detail pages."""

from django.contrib.contenttypes.models import ContentType
from netbox.plugins import PluginTemplateExtension

from .models import GraylogSidecar


class _SidecarPanel(PluginTemplateExtension):
    def right_page(self):
        request = self.context["request"]
        obj = self.context["object"]
        if not request.user.has_perm("netbox_graylog.view_graylogsidecar"):
            return ""
        sidecars = GraylogSidecar.objects.filter(
            assigned_object_type=ContentType.objects.get_for_model(obj), assigned_object_id=obj.pk
        )
        if not sidecars:
            return ""
        return self.render("netbox_graylog/inc/sidecar_panel.html", extra_context={"sidecars": sidecars})


class DeviceSidecarPanel(_SidecarPanel):
    models = ["dcim.device"]


class VMSidecarPanel(_SidecarPanel):
    models = ["virtualization.virtualmachine"]


template_extensions = [DeviceSidecarPanel, VMSidecarPanel]
