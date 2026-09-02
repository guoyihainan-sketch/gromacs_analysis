"""Validation layer: tests against real reference data, skipped by default.

Populated starting with the ticket that introduces real trajectory fixtures
(see .scratch/cli-agent-rewrite/issues/17-real-data-fixture-and-cross-backend-consistency.md).
This placeholder proves the `requires_data` marker and default deselection wiring.
"""

import pytest


@pytest.mark.requires_data
def test_requires_data_marker_is_deselected_by_default() -> None:
    raise AssertionError(
        "this test must never run under the default pytest invocation; "
        "if it ran, addopts is not deselecting requires_data"
    )
