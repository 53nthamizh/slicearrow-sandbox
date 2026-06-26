"""S3/object-store probe (v2 seam, currently a graceful stub).

When the SliceArrow env provides S3 creds, replace `status()` and `run_check()`
with real boto3 calls. For now this returns 'not configured' so the route
degrades instead of crashing.
"""

from __future__ import annotations

import os


def status() -> dict:
    if os.environ.get("S3_ENDPOINT") and os.environ.get("S3_BUCKET"):
        return {
            "configured": True,
            "reachable": None,
            "detail": "credentials present, no live check yet (v2)",
        }
    return {"configured": False, "reachable": False, "detail": "S3 env not set"}


def run_check() -> dict:
    if not (os.environ.get("S3_ENDPOINT") and os.environ.get("S3_BUCKET")):
        return {"status": "not_configured", "detail": "S3 env not set"}
    return {"status": "skipped", "detail": "live check pending v2"}
