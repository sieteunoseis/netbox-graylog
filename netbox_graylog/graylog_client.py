"""
Graylog API Client

Handles communication with Graylog's REST API for log retrieval.
"""

import logging

import requests
from django.conf import settings
from django.core.cache import cache

logger = logging.getLogger(__name__)


class GraylogAPIError(Exception):
    """Raised by the sidecar/aggregate methods so background jobs fail visibly."""

    def __init__(self, message, status_code=None):
        super().__init__(message)
        self.status_code = status_code


class GraylogClient:
    """Client for interacting with Graylog API."""

    def __init__(self):
        """Initialize the Graylog client with plugin configuration."""
        self.config = settings.PLUGINS_CONFIG.get("netbox_graylog", {})
        self.base_url = self.config.get("graylog_url", "http://graylog:9000")
        self.api_token = self.config.get("graylog_api_token", "")
        self.timeout = self.config.get("timeout", 10)
        self.cache_timeout = self.config.get("cache_timeout", 60)

    def _get_auth(self):
        """Get authentication tuple for requests."""
        # Graylog uses token:token for API token auth
        return (self.api_token, "token")

    def _get_headers(self):
        """Get default headers for API requests."""
        return {
            "Accept": "application/json",
            "X-Requested-By": "NetBox-Graylog-Plugin",
        }

    # --- Raising API helpers (sidecar sync / coverage check) ---------------

    def _request(self, method, path, *, json=None, timeout=None):
        """Call the Graylog API and return parsed JSON, raising GraylogAPIError on failure."""
        if not self.api_token:
            raise GraylogAPIError("Graylog API token not configured")
        url = f"{self.base_url.rstrip('/')}{path}"
        headers = self._get_headers()
        if json is not None:
            headers["Content-Type"] = "application/json"
        try:
            response = requests.request(
                method,
                url,
                auth=self._get_auth(),
                headers=headers,
                json=json,
                timeout=timeout or self.timeout,
            )
        except requests.Timeout as e:
            raise GraylogAPIError(f"Graylog request timed out: {path}") from e
        except requests.RequestException as e:
            raise GraylogAPIError(f"Graylog request failed for {path}: {e}") from e
        if response.status_code in (401, 403):
            raise GraylogAPIError(
                f"Graylog token lacks permission for {path} (HTTP {response.status_code}); "
                "sidecar sync needs sidecars:read",
                status_code=response.status_code,
            )
        if not response.ok:
            raise GraylogAPIError(
                f"Graylog API error for {path}: HTTP {response.status_code} {response.text[:300]}",
                status_code=response.status_code,
            )
        try:
            return response.json()
        except ValueError as e:
            raise GraylogAPIError(f"Graylog returned invalid JSON for {path}") from e

    def get_sidecars(self):
        """All sidecars Graylog knows about (GET /api/sidecars/all)."""
        return self._request("GET", "/api/sidecars/all").get("sidecars") or []

    def get_collector_names(self):
        """Collector id -> name."""
        data = self._request("GET", "/api/sidecar/collectors")
        return {c["id"]: c.get("name") or c["id"] for c in data.get("collectors") or [] if c.get("id")}

    def get_configuration_names(self):
        """Sidecar configuration id -> name."""
        data = self._request("GET", "/api/sidecar/configurations?per_page=500")
        return {c["id"]: c.get("name") or c["id"] for c in data.get("configurations") or [] if c.get("id")}

    def aggregate_terms(self, field, frm, to, limit=10000, timeout=75):
        """Message counts per value of `field` over an absolute window: {value: count}."""
        body = {
            "query": "*",
            "timerange": {"type": "absolute", "from": frm.isoformat(), "to": to.isoformat()},
            "group_by": [{"field": field, "limit": limit}],
            "metrics": [{"function": "count"}],
        }
        data = self._request("POST", "/api/search/aggregate", json=body, timeout=timeout)
        out = {}
        for row in data.get("datarows") or []:
            if len(row) >= 2 and row[0] not in (None, ""):
                out[str(row[0])] = out.get(str(row[0]), 0) + int(row[1] or 0)
        return out

    def search_logs(self, query, time_range=None, limit=None, fields=None):
        """
        Search for logs in Graylog.

        Args:
            query: Lucene query string (e.g., "source:hostname")
            time_range: Time range in seconds (default from config)
            limit: Maximum number of results (default from config)
            fields: List of fields to return (optional)

        Returns:
            dict with 'messages' list or 'error' string
        """
        if not self.api_token:
            return {"error": "Graylog API token not configured", "messages": []}

        time_range = time_range or self.config.get("time_range", 3600)
        limit = limit or self.config.get("log_limit", 50)

        # Check cache first
        cache_key = f"graylog_logs_{query}_{time_range}_{limit}"
        cached = cache.get(cache_key)
        if cached is not None:
            logger.debug(f"Returning cached results for query: {query}")
            return cached

        endpoint = f"{self.base_url}/api/search/universal/relative"

        params = {
            "query": query,
            "range": time_range,
            "limit": limit,
            "sort": "timestamp:desc",
        }

        if fields:
            params["fields"] = ",".join(fields)

        try:
            response = requests.get(
                endpoint,
                params=params,
                headers=self._get_headers(),
                auth=self._get_auth(),
                timeout=self.timeout,
                verify=False,  # Allow self-signed certs
            )
            response.raise_for_status()

            data = response.json()
            result = {
                "messages": data.get("messages", []),
                "total_results": data.get("total_results", 0),
                "time": data.get("time", 0),
                "query": query,
                "time_range": time_range,
            }

            # Cache the results
            cache.set(cache_key, result, self.cache_timeout)

            return result

        except requests.exceptions.Timeout:
            logger.error(f"Timeout connecting to Graylog: {self.base_url}")
            return {"error": "Connection timeout", "messages": []}
        except requests.exceptions.ConnectionError as e:
            logger.error(f"Connection error to Graylog: {e}")
            return {"error": f"Connection failed: {self.base_url}", "messages": []}
        except requests.exceptions.HTTPError as e:
            logger.error(f"HTTP error from Graylog: {e}")
            if e.response.status_code == 401:
                return {
                    "error": "Authentication failed - check API token",
                    "messages": [],
                }
            elif e.response.status_code == 403:
                return {
                    "error": "Permission denied - check token permissions",
                    "messages": [],
                }
            return {"error": f"HTTP error: {e.response.status_code}", "messages": []}
        except Exception as e:
            logger.exception(f"Unexpected error querying Graylog: {e}")
            return {"error": str(e), "messages": []}

    def get_logs_for_device(self, device):
        """
        Get logs for a NetBox device.

        Attempts to find logs by:
        1. Device name (FQDN or shortname) - case-insensitive regex match
        2. Primary IP address (if fallback enabled)

        For virtual chassis members, uses the chassis name (original hostname)
        instead of the member-specific name (e.g., "switch" instead of "switch.2").

        Args:
            device: NetBox Device object

        Returns:
            dict with 'messages' list or 'error' string
        """
        search_field = self.config.get("search_field", "source")
        use_fqdn = self.config.get("use_fqdn", True)
        fallback_to_ip = self.config.get("fallback_to_ip", True)

        # Build search term from device name
        # Use VC name for virtual chassis members (original hostname)
        hostname = device.virtual_chassis.name if device.virtual_chassis else device.name
        if not use_fqdn and "." in hostname:
            hostname = hostname.split(".")[0]

        # Build query - hostname with optional IP fallback using OR
        hostname_query = f"{search_field}:{hostname}*"

        if fallback_to_ip and device.primary_ip4:
            ip = str(device.primary_ip4.address).split("/")[0]
            # Combine hostname and IP queries with OR for single search
            query = f"({hostname_query} OR gl2_remote_ip:{ip} OR source:{ip})"
        else:
            query = hostname_query

        result = self.search_logs(query)
        result["search_type"] = "combined" if " OR " in query else "hostname"
        result["device_name"] = device.name
        return result

    def get_logs_for_vm(self, vm):
        """
        Get logs for a NetBox VirtualMachine.

        Args:
            vm: NetBox VirtualMachine object

        Returns:
            dict with 'messages' list or 'error' string
        """
        search_field = self.config.get("search_field", "source")
        use_fqdn = self.config.get("use_fqdn", True)
        fallback_to_ip = self.config.get("fallback_to_ip", True)

        # Build search term from VM name
        hostname = vm.name
        if not use_fqdn and "." in hostname:
            hostname = hostname.split(".")[0]

        # Try hostname first - use wildcard for matching (Graylog wildcards are case-insensitive)
        # Append * to match FQDN variations (e.g., switch01 matches switch01.example.com)
        query = f"{search_field}:{hostname}*"
        result = self.search_logs(query)

        # If no results and fallback enabled, try primary IP
        if fallback_to_ip and not result.get("messages") and not result.get("error") and vm.primary_ip4:
            ip = str(vm.primary_ip4.address).split("/")[0]
            query = f"gl2_remote_ip:{ip}"
            result = self.search_logs(query)
            if result.get("messages"):
                result["search_type"] = "ip"
            else:
                query = f"source:{ip}"
                result = self.search_logs(query)
                if result.get("messages"):
                    result["search_type"] = "source_ip"
        else:
            result["search_type"] = "hostname"

        result["vm_name"] = vm.name
        return result

    def get_log_summary(self, time_range=3600, cache_timeout=120):
        """Get aggregate log volume and error/warning counts.

        Args:
            time_range: Time window in seconds
            cache_timeout: Cache duration in seconds

        Returns:
            dict with {total, errors, warnings, cached} or {error}
        """
        cache_key = f"graylog_log_summary_{time_range}"
        cached = cache.get(cache_key)
        if cached is not None:
            cached["cached"] = True
            return cached

        # Get total count
        total_result = self.search_logs("*", time_range=time_range, limit=1)
        if total_result.get("error"):
            return {"error": total_result["error"]}

        # Get error count (syslog level 3)
        error_result = self.search_logs("level:3", time_range=time_range, limit=1)
        # Get warning count (syslog level 4)
        warning_result = self.search_logs("level:4", time_range=time_range, limit=1)

        summary = {
            "total": total_result.get("total_results", 0),
            "errors": error_result.get("total_results", 0),
            "warnings": warning_result.get("total_results", 0),
            "cached": False,
        }
        cache.set(cache_key, summary, cache_timeout)
        return summary


# Singleton instance
_client = None


def get_client():
    """Get or create the Graylog client singleton."""
    global _client
    if _client is None:
        _client = GraylogClient()
    return _client
