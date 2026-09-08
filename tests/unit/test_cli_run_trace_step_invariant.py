"""`_trace_step_from_execution`'s narrowing seam: no bare `assert` (see
`core/skill.py`'s module docstring -- `python -O` strips `assert`, so it
must not carry runtime type-narrowing weight). A `StepExecution` that is
neither blocked, nor errored, nor carries a result violates the type's own
invariant and must raise `InternalError`, not silently crash on `python -O`.
"""

from __future__ import annotations

import pytest

from gmx_agent.core.errors import InternalError
from gmx_agent.core.orchestrator import StepExecution
from gmx_agent.core.run_serialization import trace_step_from_execution


def test_execution_with_neither_result_nor_error_nor_blocked_raises_internal_error() -> None:
    execution = StepExecution(
        skill="rmsd",
        result=None,
        error=None,
        duration_s=0.0,
        fingerprint="abc",
        input_files=(),
        blocked=False,
    )

    with pytest.raises(InternalError):
        trace_step_from_execution(execution, backend_name="mdanalysis")
