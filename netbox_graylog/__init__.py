"""
NetBox Graylog Plugin

Display recent Graylog logs in Device and VirtualMachine detail pages.
"""

import logging

from netbox.plugins import PluginConfig

__version__ = "1.2.0"

logger = logging.getLogger(__name__)


class GraylogConfig(PluginConfig):
    """Plugin configuration for NetBox Graylog integration."""

    name = "netbox_graylog"
    verbose_name = "Graylog"
    description = "Display recent Graylog logs in device and VM detail pages"
    version = __version__
    author = "Jeremy Worden"
    author_email = "jeremy.worden@gmail.com"
    base_url = "graylog"
    min_version = "4.0.0"
    max_version = "5.99"

    # Required settings - plugin won't load without these
    required_settings = []

    # Default configuration values
    default_settings = {
        "top_level_menu": True,
        "tab_weight": 9004,
        "graylog_url": "http://graylog:9000",
        "graylog_api_token": "",
        "log_limit": 50,
        "time_range": 3600,  # 1 hour in seconds
        "timeout": 10,  # API timeout in seconds
        "cache_timeout": 60,  # Cache results for 60 seconds
        "search_field": "source",  # Field to search (source, gl2_remote_ip)
        "use_fqdn": True,  # Use FQDN for hostname matching
        "fallback_to_ip": True,  # Fall back to primary IP if hostname not found
        # Sidecar sync (minutes; 0 = manual only). Set 0 on any second instance sharing the database.
        "sidecar_sync_interval": 60,
        "sync_user": "",  # username scheduled runs change-log as
        # Coverage check: NetBox objects that should be logging to Graylog
        "coverage_check_interval": 60,
        "coverage_lookback_hours": 12,
        "coverage_remote_ip_lookback_hours": 24,
        "coverage_include_vms": True,
        "coverage_require_primary_ip": True,
        "coverage_status": "active",
        "coverage_tenants": ["ohsu"],
        "coverage_roles": [],
        "coverage_tag": "",
        "coverage_exclude_roles": ["Wireless Voice Badge", "Hypervisor", "Voice Gateway"],
        "coverage_exclude_names": [],
    }

    def ready(self):
        """Register endpoint view if netbox_endpoints is available."""
        super().ready()
        from . import jobs, widgets  # noqa: F401

        self._register_endpoint_views()

    def _register_endpoint_views(self):
        """Register Graylog Logs tab for Endpoints if plugin is installed."""
        import sys

        # Quick check if netbox_endpoints is available
        if "netbox_endpoints" not in sys.modules:
            try:
                import importlib.util

                if importlib.util.find_spec("netbox_endpoints") is None:
                    logger.debug("netbox_endpoints not installed, skipping endpoint view registration")
                    return
            except Exception:
                logger.debug("netbox_endpoints not available, skipping endpoint view registration")
                return

        try:
            from django.shortcuts import render
            from netbox.views import generic
            from netbox_endpoints.models import Endpoint
            from utilities.views import ViewTab, register_model_view

            from .views import TAB_WEIGHT

            @register_model_view(Endpoint, name="graylog_logs", path="logs")
            class EndpointGraylogLogsView(generic.ObjectView):
                """Display Graylog logs for an Endpoint with async loading."""

                queryset = Endpoint.objects.all()
                template_name = "netbox_graylog/endpoint_logs_tab.html"

                tab = ViewTab(
                    label="Graylog",
                    weight=TAB_WEIGHT,
                    permission="netbox_endpoints.view_endpoint",
                    hide_if_empty=False,
                )

                def get(self, request, pk):
                    endpoint = Endpoint.objects.get(pk=pk)
                    time_range = request.GET.get("range", "")
                    return render(
                        request,
                        self.template_name,
                        {
                            "object": endpoint,
                            "tab": self.tab,
                            "loading": True,
                            "time_range_param": time_range,
                        },
                    )

            logger.info("Registered Graylog Logs tab for Endpoint model")
        except ImportError:
            logger.debug("netbox_endpoints not installed, skipping endpoint view registration")
        except Exception as e:
            logger.warning(f"Could not register endpoint views: {e}")


config = GraylogConfig
