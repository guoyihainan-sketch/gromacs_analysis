"""Importing this module always raises, simulating a third-party skill
package that is broken (missing dependency, syntax mistake in a code path
executed at import time, etc.)."""

from __future__ import annotations

raise ImportError("simulated broken third-party skill: cannot be imported")
