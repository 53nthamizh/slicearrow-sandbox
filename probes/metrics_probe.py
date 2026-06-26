"""Prometheus metrics probe (v2 seam, currently a graceful stub).

Renders a minimal text payload that scrapers will accept without errors.
Add counters/gauges/histograms when actual metrics exist.
"""

from __future__ import annotations

import os

METRICS_AVAILABLE = bool(os.environ.get("ENABLE_PROMETHEUS"))


def status() -> dict:
    return {
        "configured": METRICS_AVAILABLE,
        "detail": "prometheus client not wired (v2)" if not METRICS_AVAILABLE else "ok",
    }


def render() -> str:
    if not METRICS_AVAILABLE:
        return "# metrics disabled (set ENABLE_PROMETHEUS=1 to enable)\n"
    # v2: return real prometheus_client output here.
    return "# metrics enabled but no series registered yet\n"
