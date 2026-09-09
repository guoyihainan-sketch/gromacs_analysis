"""summary_metrics seam: empty series must be a UserInputError, not a raw statistics crash."""

from __future__ import annotations

import pytest

from gmx_agent.core.errors import UserInputError
from gmx_agent.core.skill import summary_metrics


def test_summary_metrics_empty_values_raise_user_input_error() -> None:
    with pytest.raises(UserInputError, match="empty trajectory or empty selection"):
        summary_metrics("rmsd", [], unit="nm")


def test_summary_metrics_empty_selection_context_names_the_selection() -> None:
    with pytest.raises(UserInputError, match="empty selection"):
        summary_metrics("rmsf", [], unit="nm", what="selection")


def test_summary_metrics_empty_trajectory_context_names_the_trajectory() -> None:
    with pytest.raises(UserInputError, match="empty trajectory"):
        summary_metrics("rmsd", [], unit="nm", what="trajectory")
