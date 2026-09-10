"""Child-process environment overlays.

``os.environ`` may only be read inside ``gmx_agent/config/``. Backends
ask here for a copy they can pass to ``subprocess.run(..., env=...)``.
"""

from __future__ import annotations

import os


def child_env() -> dict[str, str]:
    env = os.environ.copy()
    env["LC_NUMERIC"] = "C"
    return env
