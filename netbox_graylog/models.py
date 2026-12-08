from django.contrib.contenttypes.fields import GenericForeignKey
from django.db import models
from django.urls import reverse
from netbox.models import NetBoxModel

from .choices import SIDECAR_ASSIGNABLE_MODELS, SidecarStatusChoices


class Graylog(models.Model):
    """Unmanaged model to register custom permissions for the Graylog plugin."""

    # Excluded from NetBox's /core/system/ object-count loop; the model has no DB table.
    _netbox_private = True

    class Meta:
        managed = False
        default_permissions = ()
        permissions = (("configure_graylog", "Can configure Graylog plugin settings"),)


class GraylogSidecar(NetBoxModel):
    """A Graylog managed sidecar node, synced from /api/sidecars/all."""

    node_id = models.CharField(max_length=100, unique=True)
    node_name = models.CharField(max_length=255)
    assigned_object_type = models.ForeignKey(
        to="contenttypes.ContentType",
        on_delete=models.PROTECT,
        limit_choices_to=SIDECAR_ASSIGNABLE_MODELS,
        related_name="+",
        blank=True,
        null=True,
    )
    assigned_object_id = models.PositiveBigIntegerField(blank=True, null=True)
    assigned_object = GenericForeignKey(ct_field="assigned_object_type", fk_field="assigned_object_id")
    operating_system = models.CharField(max_length=50, blank=True)
    ip_address = models.CharField(max_length=100, blank=True)
    sidecar_version = models.CharField(max_length=50, blank=True)
    status = models.CharField(max_length=20, choices=SidecarStatusChoices, default=SidecarStatusChoices.UNKNOWN)
    status_message = models.CharField(max_length=500, blank=True)
    collectors = models.JSONField(default=list, blank=True)
    first_seen = models.DateTimeField(blank=True, null=True)
    last_seen = models.DateTimeField(blank=True, null=True)
    missing_since = models.DateTimeField(blank=True, null=True)
    last_synced = models.DateTimeField(blank=True, null=True)

    class Meta:
        ordering = ("node_name",)
        verbose_name = "Graylog sidecar"
        verbose_name_plural = "Graylog sidecars"
        indexes = (models.Index(fields=("assigned_object_type", "assigned_object_id")),)

    def __str__(self):
        return self.node_name or self.node_id

    def get_absolute_url(self):
        return reverse("plugins:netbox_graylog:graylogsidecar", args=[self.pk])

    def get_status_color(self):
        return SidecarStatusChoices.colors.get(self.status)

    @property
    def collectors_running(self):
        return sum(1 for c in self.collectors or [] if c.get("status") == "running")
