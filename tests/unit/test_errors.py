"""classify() seam: raw exceptions in, GmxAgentError subclass with a retry policy out."""

import pytest

from gmx_agent.core.errors import (
    BackendError,
    GmxAgentError,
    InternalError,
    LLMError,
    RetryPolicy,
    UserInputError,
    classify,
)


def test_file_not_found_classifies_as_non_retriable_user_input_error() -> None:
    error = classify(FileNotFoundError("no such file: traj.xtc"))

    assert isinstance(error, UserInputError)
    assert error.retry_policy == RetryPolicy.NEVER
    assert "traj.xtc" in str(error)


def test_bad_value_classifies_as_non_retriable_user_input_error() -> None:
    error = classify(ValueError("selection string is empty"))

    assert isinstance(error, UserInputError)
    assert error.retry_policy == RetryPolicy.NEVER


def test_os_error_classifies_as_retriable_backend_error() -> None:
    error = classify(PermissionError("cannot read /data/traj.xtc"))

    assert isinstance(error, BackendError)
    assert error.retry_policy == RetryPolicy.RETRIABLE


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
