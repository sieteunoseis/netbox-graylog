import django_tables2 as tables
from netbox.tables import NetBoxTable, columns

from .models import GraylogSidecar

__all__ = ("GraylogSidecarTable",)


class GraylogSidecarTable(NetBoxTable):
    node_name = tables.Column(linkify=True, verbose_name="Name")
    assigned_object = tables.Column(linkify=True, orderable=False, verbose_name="NetBox object")
    operating_system = tables.Column(verbose_name="OS")
    sidecar_version = tables.Column(verbose_name="Version")
    status = columns.ChoiceFieldColumn()
    collectors = tables.TemplateColumn(
        template_code="{{ record.collectors_running }}/{{ record.collectors|length }} running",
        orderable=False,
        verbose_name="Collectors",
    )
    last_seen = columns.DateTimeColumn()
    missing_since = columns.DateTimeColumn()
    tags = columns.TagColumn(url_name="plugins:netbox_graylog:graylogsidecar_list")
    actions = columns.ActionsColumn(actions=("delete", "changelog"))  # no edit view: rows come from the sync

    class Meta(NetBoxTable.Meta):
        model = GraylogSidecar
        fields = (
            "pk",
            "id",
            "node_name",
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
        )
        default_columns = (
            "node_name",
            "assigned_object",
            "operating_system",
            "sidecar_version",
            "status",
            "collectors",
            "last_seen",
            "missing_since",
        )
