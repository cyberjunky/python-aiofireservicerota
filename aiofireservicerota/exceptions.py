"""Exceptions of aiofireservicerota."""

from __future__ import annotations

from typing import Any


class FireServiceRotaError(Exception):
    """A request to FireServiceRota failed.

    status is the HTTP status of the response, or None when there was no
    response. A 4xx status means the request was refused and will be refused
    again; other failures may be temporary.
    """

    def __init__(self, message: str, status: int | None = None) -> None:
        super().__init__(message)
        self.status = status


class FireServiceRotaConnectionError(FireServiceRotaError):
    """FireServiceRota could not be reached, or did not answer in time."""


class FireServiceRotaAuthenticationError(FireServiceRotaError):
    """The credentials are wrong, or the tokens no longer work.

    Sign in again with login().
    """


class FireServiceRotaScheduleWarningError(FireServiceRotaError):
    """A schedule change would cause schedule warnings.

    For example because the station would be short of people. The change was
    not saved; it can be saved anyway with ignore_schedule_warnings=True.
    """

    def __init__(
        self, message: str, schedule_warnings: dict[str, Any] | None = None
    ) -> None:
        super().__init__(message, 422)
        self.schedule_warnings: dict[str, Any] = schedule_warnings or {}
