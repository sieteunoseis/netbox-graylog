from netbox.api.viewsets import NetBoxReadOnlyModelViewSet

from .. import filtersets
from ..models import GraylogSidecar
from .serializers import GraylogSidecarSerializer


class GraylogSidecarViewSet(NetBoxReadOnlyModelViewSet):
    """Graylog sidecars synced from Graylog (read-only)."""

    queryset = GraylogSidecar.objects.prefetch_related("assigned_object", "tags")
    serializer_class = GraylogSidecarSerializer
    filterset_class = filtersets.GraylogSidecarFilterSet
