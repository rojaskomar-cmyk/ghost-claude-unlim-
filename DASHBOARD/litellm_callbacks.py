from __future__ import annotations

import json
import urllib.request

import os

_PORT = os.environ.get("GATEWAY_PORT", "4000")
DASHBOARD_STATS_URL = f"http://127.0.0.1:{_PORT}/api/stats/record"


def log_success_event(kwargs, response_obj, start_time, end_time):
    _post_event("success", kwargs, start_time, end_time)


def log_failure_event(kwargs, response_obj, start_time, end_time):
    _post_event("failure", kwargs, start_time, end_time)


def _post_event(event_type, kwargs, start_time, end_time):
    try:
        latency_ms = 0
        try:
            latency_ms = (end_time - start_time).total_seconds() * 1000
        except Exception:
            pass
        api_key = kwargs.get("api_key", "") or ""
        payload = {
            "type": event_type,
            "model": kwargs.get("model", "unknown"),
            "api_key_prefix": api_key[:6] if api_key else "??????",
            "latency_ms": latency_ms,
            "error": str(kwargs.get("exception", "")) if event_type == "failure" else "",
        }
        data = json.dumps(payload).encode()
        req = urllib.request.Request(
            DASHBOARD_STATS_URL,
            data=data,
            headers={"Content-Type": "application/json"},
        )
        urllib.request.urlopen(req, timeout=2)
    except Exception:
        pass
