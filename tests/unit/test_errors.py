"""classify() seam: raw exceptions in, GmxAgentError subclass with a retry policy out."""

from concurrent.futures.process import BrokenProcessPool

import numpy as np
import pytest
from pydantic import BaseModel, ValidationError

from gmx_agent.core.errors import (
    BackendError,
    GmxAgentError,
    InternalError,
    LLMError,
    ProcessPoolBrokenError,
    RetryPolicy,
    UserInputError,
    classify,
)


def test_file_not_found_classifies_as_non_retriable_user_input_error() -> None:
    error = classify(FileNotFoundError("no such file: traj.xtc"))

    assert isinstance(error, UserInputError)
    assert error.retry_policy == RetryPolicy.NEVER
    assert "traj.xtc" in str(error)


def test_bare_value_error_classifies_as_internal_error() -> None:
    error = classify(ValueError("reshape"))

    assert isinstance(error, InternalError)
    assert error.retry_policy == RetryPolicy.NEVER


def test_numpy_style_value_error_classifies_as_internal_error() -> None:
    with pytest.raises(ValueError) as exc_info:
        np.ones(6).reshape(2, 4)

    error = classify(exc_info.value)
    assert isinstance(error, InternalError)
    assert error.retry_policy == RetryPolicy.NEVER


def test_pydantic_validation_error_classifies_as_user_input_error() -> None:
    class _Sample(BaseModel):
        n: int

    with pytest.raises(ValidationError) as exc_info:
        _Sample.model_validate({"n": "not-an-int"})

    error = classify(exc_info.value)
    assert isinstance(error, UserInputError)
    assert error.retry_policy == RetryPolicy.NEVER


def test_os_error_classifies_as_retriable_backend_error() -> None:
    error = classify(PermissionError("cannot read traj.xtc"))

    assert isinstance(error, BackendError)
    assert error.retry_policy == RetryPolicy.RETRIABLE


def test_broken_process_pool_classifies_as_retriable_backend_error_with_actionable_message() -> (
    None
):
    """`BrokenProcessPool` subclasses `RuntimeError`, not `OSError` -- without this
    branch it falls through to `InternalError` ("framework bug") when the real
    cause is almost always the OOM killer, which is user-actionable.
    """
    error = classify(BrokenProcessPool("A process in the process pool was terminated"))

    assert isinstance(error, ProcessPoolBrokenError)
    assert isinstance(error, BackendError)
    assert error.retry_policy == RetryPolicy.RETRIABLE
    assert "--workers 1" in str(error)
    assert "OOM" in str(error) or "memory" in str(error).lower()


def test_unrecognized_exception_classifies_as_non_retriable_internal_error() -> None:
    error = classify(RuntimeError("unexpected state"))

    assert isinstance(error, InternalError)
    assert error.retry_policy == RetryPolicy.NEVER


def test_already_classified_error_passes_through_unchanged() -> None:
    original = UserInputError("bad path")

    assert classify(original) is original


@pytest.mark.parametrize("error_cls", [UserInputError, BackendError, LLMError, InternalError])
def test_every_error_class_has_a_retry_policy(error_cls: type[GmxAgentError]) -> None:
    assert isinstance(error_cls.retry_policy, RetryPolicy)
