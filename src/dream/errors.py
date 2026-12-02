"""Errors and exit codes of the CLI. All modules raise DreamError or a subclass."""
from __future__ import annotations

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_USAGE = 2
EXIT_LOCKED = 3
EXIT_NOT_AUTHORIZED = 4
EXIT_BUDGET = 5
EXIT_STALE = 6
EXIT_NOT_IMPLEMENTED = 64


class DreamError(Exception):
    """A failure with a message for the user and an exit code."""

    exit_code = EXIT_FAILED

    def __init__(self, message: str, exit_code: int | None = None):
        super().__init__(message)
        if exit_code is not None:
            self.exit_code = exit_code


class UsageError(DreamError):
    exit_code = EXIT_USAGE


class LockedError(DreamError):
    exit_code = EXIT_LOCKED


class NotAuthorizedError(DreamError):
    exit_code = EXIT_NOT_AUTHORIZED


class BudgetError(DreamError):
    exit_code = EXIT_BUDGET


class StaleError(DreamError):
    exit_code = EXIT_STALE
