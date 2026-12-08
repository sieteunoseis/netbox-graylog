from django.db.models import Q
from utilities.choices import ChoiceSet


class SidecarStatusChoices(ChoiceSet):
    RUNNING = "running"
    FAILING = "failing"
    STOPPED = "stopped"
    UNKNOWN = "unknown"
    INACTIVE = "inactive"
    MISSING = "missing"

    CHOICES = [
        (RUNNING, "Running", "green"),
        (FAILING, "Failing", "red"),
        (STOPPED, "Stopped", "orange"),
        (UNKNOWN, "Unknown", "gray"),
        (INACTIVE, "Inactive", "orange"),
        (MISSING, "Missing", "black"),
    ]


SIDECAR_ASSIGNABLE_MODELS = Q(app_label="dcim", model="device") | Q(app_label="virtualization", model="virtualmachine")
