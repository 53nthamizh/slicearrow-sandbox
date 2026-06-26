"""Database introspection helper.

Sits next to the app so v2 can swap in connection pooling or a real ORM
without touching `app.py`. Imported lazily from `app` to avoid the
circular import at module load time.
"""

from __future__ import annotations

import importlib
import sys


def status() -> dict:
    app_mod = sys.modules.get("app") or importlib.import_module("app")
    return app_mod.db_status()
