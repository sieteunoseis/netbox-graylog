from django.contrib.contenttypes.models import ContentType
from netbox.api.fields import ChoiceField, ContentTypeField
from netbox.api.gfk_fields import GFKSerializerField
from netbox.api.serializers import NetBoxModelSerializer
from rest_framework import serializers

from ..choices import SIDECAR_ASSIGNABLE_MODELS, SidecarStatusChoices
from ..models import GraylogSidecar


class GraylogSidecarSerializer(NetBoxModelSerializer):
    url = serializers.HyperlinkedIdentityField(view_name="plugins-api:netbox_graylog-api:graylogsidecar-detail")
    status = ChoiceField(choices=SidecarStatusChoices, read_only=True)
    assigned_object_type = ContentTypeField(
        queryset=ContentType.objects.filter(SIDECAR_ASSIGNABLE_MODELS), required=False, allow_null=True
    )
    assigned_object = GFKSerializerField(read_only=True)
    collectors = serializers.JSONField(read_only=True)

    class Meta:
        model = GraylogSidecar
        fields = (
            "id",
            "url",
            "display",
            "node_id",
            "node_name",
            "assigned_object_type",
            "assigned_object_id",
            "assigned_object",
            "operating_system",
            "ip_address",
            "sidecar_version",
            "status",
            "status_message",
            "collectors",
            "first_seen",
            "last_seen",
            "missing_since",
            "last_synced",
            "tags",
            "custom_fields",
            "created",
            "last_updated",
        )
        brief_fields = ("id", "url", "display", "node_name", "status")
