"""
URL routing for NetBox Graylog Plugin.
"""

from django.urls import include, path
from utilities.urls import get_model_urls

from . import sidecar_views  # noqa: F401  (registers the sidecar model views)
from . import views
from .views import ENDPOINTS_PLUGIN_INSTALLED

urlpatterns = [
    path("settings/", views.GraylogSettingsView.as_view(), name="settings"),
    path("test-connection/", views.TestConnectionView.as_view(), name="test_connection"),
    path("device/<int:pk>/content/", views.DeviceGraylogContentView.as_view(), name="device_content"),
    path("vm/<int:pk>/content/", views.VMGraylogContentView.as_view(), name="vm_content"),
    path("sidecars/", include(get_model_urls("netbox_graylog", "graylogsidecar", detail=False))),
    path("sidecars/<int:pk>/", include(get_model_urls("netbox_graylog", "graylogsidecar"))),
    path("jobs/", views.GraylogJobsView.as_view(), name="jobs"),
    path("jobs/run/<str:job>/", views.RunJobNowView.as_view(), name="run_job"),
    path("coverage/", views.CoverageView.as_view(), name="coverage"),
]

# Add endpoint URLs if netbox_endpoints is installed
if ENDPOINTS_PLUGIN_INSTALLED:
    urlpatterns.append(
        path("endpoint/<int:pk>/content/", views.EndpointGraylogContentView.as_view(), name="endpoint_content"),
    )
