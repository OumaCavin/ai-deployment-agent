"""Errors that carry an operator-facing remedy.

A missing credential is not a defect in the agent, it is an incomplete setup.
The error type therefore keeps the message and the remedy apart so the command
line can print both without a stack trace.
"""

from __future__ import annotations


class ConfigurationError(RuntimeError):
    """Raised when a required configuration value is missing."""

    def __init__(self, message: str, hint: str = "") -> None:
        super().__init__(message)
        self.message = message
        self.hint = hint
