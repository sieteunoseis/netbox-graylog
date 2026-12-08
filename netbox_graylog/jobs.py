"""Background jobs: Graylog sidecar sync and coverage check (intervals in minutes; 0 = manual only)."""

from django.conf import settings
from netbox.jobs import JobRunner, system_job

from .sidecar_sync import sync_sidecars

_CONFIG = settings.PLUGINS_CONFIG.get("netbox_graylog", {})
SIDECAR_SYNC_INTERVAL = int(_CONFIG.get("sidecar_sync_interval", 60) or 0)


class SidecarSyncJob(JobRunner):
    class Meta:
        name = "Graylog sidecar sync"

    def run(self, *args, **kwargs):
        self.job.data = sync_sidecars(user=self.job.user, log=self.logger)


if SIDECAR_SYNC_INTERVAL > 0:
    SidecarSyncJob = system_job(interval=SIDECAR_SYNC_INTERVAL)(SidecarSyncJob)
