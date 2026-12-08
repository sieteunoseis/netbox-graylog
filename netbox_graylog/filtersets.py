import django_filters
from django.db.models import Q
from netbox.filtersets import NetBoxModelFilterSet

from .choices import SidecarStatusChoices
from .models import GraylogSidecar

__all__ = ("GraylogSidecarFilterSet",)


class GraylogSidecarFilterSet(NetBoxModelFilterSet):
    status = django_filters.MultipleChoiceFilter(choices=SidecarStatusChoices)
    operating_system = django_filters.CharFilter(lookup_expr="iexact")
    sidecar_version = django_filters.CharFilter()
    assigned = django_filters.BooleanFilter(method="filter_assigned", label="Matched to a NetBox object")
    device_id = django_filters.NumberFilter(method="filter_device_id", label="Device (ID)")
    virtual_machine_id = django_filters.NumberFilter(method="filter_vm_id", label="Virtual machine (ID)")

    class Meta:
        model = GraylogSidecar
        fields = ("id", "node_id", "node_name", "status", "operating_system", "sidecar_version", "ip_address")

    def search(self, queryset, name, value):
        if not value.strip():
            return queryset
        return queryset.filter(Q(node_name__icontains=value) | Q(ip_address__icontains=value))

    def filter_assigned(self, queryset, name, value):
        return queryset.filter(assigned_object_id__isnull=not value)

    def _by_object(self, queryset, app_label, model, value):
        return queryset.filter(
            assigned_object_type__app_label=app_label, assigned_object_type__model=model, assigned_object_id=value
        )

    def filter_device_id(self, queryset, name, value):
        return self._by_object(queryset, "dcim", "device", value)

    def filter_vm_id(self, queryset, name, value):
        return self._by_object(queryset, "virtualization", "virtualmachine", value)
