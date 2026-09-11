"""The four-class error taxonomy and its sole classification function.

Every exception that escapes a business-logic boundary is routed through
`classify()` before it reaches the user. This keeps "what does the user see"
and "should this be retried" decisions in one place instead of scattered
across call sites.
"""

from __future__ import annotations

from concurrent.futures.process import BrokenProcessPool
from enum import StrEnum
from typing import ClassVar

from pydantic import ValidationError


class RetryPolicy(StrEnum):
    """Whether a caller may reasonably retry after this error."""

    NEVER = "never"
    RETRIABLE = "retriable"


class GmxAgentError(Exception):
    """Base of the error taxonomy. Never raised directly."""

    retry_policy: ClassVar[RetryPolicy] = RetryPolicy.NEVER

    def __init__(self, message: str, *, cause: BaseException | None = None) -> None:
        super().__init__(message)
        self.message = message
        if cause is not None:
            self.__cause__ = cause

    def __str__(self) -> str:
        return self.message


class UserInputError(GmxAgentError):
    """The user supplied something wrong: a bad path, a bad argument, bad data."""

    retry_policy = RetryPolicy.NEVER


class BackendError(GmxAgentError):
    """A compute backend failed or cannot satisfy what was asked of it."""

    retry_policy = RetryPolicy.RETRIABLE


class StepTimeoutError(BackendError):
    """This worker exceeded ``--step-timeout`` (POSIX SIGALRM / setitimer)."""


class ProcessPoolBrokenError(BackendError):
    """A worker exited without returning; the shared process pool is unusable."""


class LLMError(GmxAgentError):
    """The LLM orchestration layer failed against a reachable inference service."""

    retry_policy = RetryPolicy.RETRIABLE


class InternalError(GmxAgentError):
    """A framework invariant was violated. Never the user's fault."""

    retry_policy = RetryPolicy.NEVER


def classify(exc: BaseException) -> GmxAgentError:
    """Map a raw exception to the error taxonomy. The sole source of truth for that mapping."""
    if isinstance(exc, GmxAgentError):
        return exc
    # BrokenProcessPool subclasses RuntimeError, not OSError, so without this
    # branch it falls through to InternalError ("framework bug"). The near-universal
    # real cause is the OOM killer terminating a worker -- retriable and
    # user-actionable, not a framework invariant violation.
    if isinstance(exc, BrokenProcessPool):
        return ProcessPoolBrokenError(
            "A worker process exited abnormally without returning a result "
            "(most commonly the OOM killer terminating it due to insufficient "
            "memory). Retry with --workers 1, or reduce the trajectory size to "
            "lower per-worker memory usage.",
            cause=exc,
        )
    if isinstance(exc, (FileNotFoundError, IsADirectoryError, NotADirectoryError)):
        return UserInputError(str(exc), cause=exc)
    if isinstance(exc, ValidationError):
        return UserInputError(str(exc), cause=exc)
    if isinstance(exc, OSError):
        return BackendError(str(exc), cause=exc)
    return InternalError(str(exc), cause=exc)
