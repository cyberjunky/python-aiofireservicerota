"""Models of aiofireservicerota."""

from __future__ import annotations

import datetime as dt
from dataclasses import dataclass, replace
from enum import StrEnum
from typing import Any


class IntervalKind(StrEnum):
    """What decides the availability of a schedule interval."""

    STANDBY_DUTY = "standby_duty"
    """A rostered standby duty (kazernedienst)."""
    EXCEPTION = "exception"
    """A one-off change the user made, for example with the app."""
    RECURRING = "recurring"
    """The user's recurring (weekly) schedule."""


@dataclass(frozen=True, slots=True)
class Membership:
    """A membership of the user: their place at one station."""

    id: int
    group_id: int
    callsign: str | None = None
    plannable: bool | None = None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Membership:
        """Build a membership from a Membership of the API."""
        return cls(
            id=data["id"],
            group_id=data["group_id"],
            callsign=data.get("callsign") or None,
            plannable=data.get("plannable"),
        )


@dataclass(frozen=True, slots=True)
class Group:
    """A group, such as a station or a region."""

    id: int
    name: str

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Group:
        """Build a group from a Group of the API."""
        return cls(id=data["id"], name=data.get("name") or f"Group {data['id']}")


@dataclass(frozen=True, slots=True)
class AvailabilityCode:
    """A reason that can be attached to availability, such as holiday."""

    id: int
    name: str
    short_code: str
    color: str | None = None
    available_for_crewing: bool | None = None

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> AvailabilityCode:
        """Build a code from an AvailabilityCode of the API."""
        return cls(
            id=data["id"],
            name=data["name"],
            short_code=data.get("short_code") or "",
            color=data.get("html_color"),
            available_for_crewing=data.get("available_for_crewing"),
        )


@dataclass(frozen=True, slots=True)
class ScheduleInterval:
    """A period with one availability, from a combined schedule."""

    start: dt.datetime
    end: dt.datetime
    available: bool
    kind: IntervalKind
    comments: str | None = None
    availability_code_id: int | None = None
    assigned_function_ids: tuple[int, ...] = ()

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> ScheduleInterval:
        """Build an interval from a CombinedScheduleInterval of the API."""
        detailed = data.get("detailed_availability") or {}
        if detailed.get("standby_duty") is not None:
            kind = IntervalKind.STANDBY_DUTY
        elif detailed.get("exception") is not None:
            kind = IntervalKind.EXCEPTION
        else:
            kind = IntervalKind.RECURRING
        return cls(
            start=parse_time(data["start_time"]),
            end=parse_time(data["end_time"]),
            available=bool(data["available"]),
            kind=kind,
            comments=data.get("comments") or None,
            availability_code_id=data.get("availability_code_id"),
            assigned_function_ids=tuple(data.get("assigned_function_ids") or ()),
        )

    def continues_with(self, other: ScheduleInterval) -> bool:
        """True if other starts where this ends, with the same availability."""
        return self.end == other.start and (
            replace(self, start=other.start, end=other.end) == other
        )


def parse_time(value: str) -> dt.datetime:
    """Parse an ISO 8601 time from the API into an aware datetime."""
    parsed = dt.datetime.fromisoformat(value)
    if parsed.tzinfo is None:
        # The API documents UTC as the default time zone
        parsed = parsed.replace(tzinfo=dt.UTC)
    return parsed


def require_aware(*values: dt.datetime) -> None:
    """Raise ValueError for a datetime without a time zone."""
    for value in values:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError(f"{value!r} has no time zone")


def day_range(start: dt.datetime, end: dt.datetime) -> tuple[dt.datetime, dt.datetime]:
    """Widen start and end to whole days, in the time zone of each.

    The combined schedule endpoints only accept times at the start of a day.
    Pass datetimes with a zoneinfo or datetime.timezone time zone.
    """
    require_aware(start, end)
    first = start.replace(hour=0, minute=0, second=0, microsecond=0)
    last = end.replace(hour=0, minute=0, second=0, microsecond=0)
    if last < end:
        last = _next_midnight(last)
    if last <= first:
        last = _next_midnight(first)
    return first, last


def _next_midnight(midnight: dt.datetime) -> dt.datetime:
    """The start of the next day in the same time zone, across DST changes."""
    day = midnight.date() + dt.timedelta(days=1)
    return dt.datetime.combine(day, dt.time(0), tzinfo=midnight.tzinfo)


def merge_intervals(intervals: list[ScheduleInterval]) -> list[ScheduleInterval]:
    """Sort intervals and join neighbours that have the same availability.

    The API splits intervals at day boundaries and wherever another layer of
    the schedule changes; one period of the same availability reads better.
    """
    merged: list[ScheduleInterval] = []
    for interval in sorted(intervals, key=lambda i: (i.start, i.end)):
        if merged and merged[-1].continues_with(interval):
            merged[-1] = replace(merged[-1], end=interval.end)
        else:
            merged.append(interval)
    return merged
