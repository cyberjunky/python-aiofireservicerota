"""Tests for reading and changing the availability schedule."""

from __future__ import annotations

import datetime as dt
from typing import Any
from zoneinfo import ZoneInfo

import pytest

from aiofireservicerota import (
    FireServiceRota,
    FireServiceRotaConnectionError,
    FireServiceRotaError,
    FireServiceRotaScheduleWarningError,
    IntervalKind,
    Membership,
    ScheduleInterval,
)
from aiofireservicerota.models import day_range, merge_intervals, parse_time

from .conftest import API, FakeApi

AMS = ZoneInfo("Europe/Amsterdam")
SCHEDULE = f"{API}/memberships/7/combined_schedule"
EXCEPTIONS = f"{API}/memberships/7/schedule_exceptions"


def at(day: int, hour: int = 0, minute: int = 0) -> dt.datetime:
    return dt.datetime(2026, 12, day, hour, minute, tzinfo=AMS)


def interval(
    start: str, end: str, available: bool = True, **detailed: Any
) -> dict[str, Any]:
    return {
        "start_time": start,
        "end_time": end,
        "available": available,
        "active": True,
        "assigned_function_ids": [],
        "detailed_availability": {
            "standby_duty": None,
            "recurring": available,
            "exception": None,
            **detailed,
        },
    }


# --- models ---------------------------------------------------------------


def test_parse_time_handles_offsets_and_utc() -> None:
    assert parse_time("2026-12-11T18:00:00.000+01:00") == at(11, 18)
    assert parse_time("2026-12-11T17:00:00Z") == at(11, 18)
    # No time zone: the API documents UTC
    assert parse_time("2026-12-11T17:00:00") == at(11, 18)


@pytest.mark.parametrize(
    ("detailed", "kind"),
    [
        ({"standby_duty": True}, IntervalKind.STANDBY_DUTY),
        ({"standby_duty": False, "exception": True}, IntervalKind.STANDBY_DUTY),
        ({"exception": False}, IntervalKind.EXCEPTION),
        ({"exception": True}, IntervalKind.EXCEPTION),
        ({}, IntervalKind.RECURRING),
    ],
)
def test_interval_kind(detailed: dict[str, Any], kind: IntervalKind) -> None:
    data = interval("2026-12-11T18:00:00+01:00", "2026-12-11T22:00:00+01:00")
    data["detailed_availability"].update(detailed)
    assert ScheduleInterval.from_api(data).kind is kind


def test_merge_joins_only_identical_neighbours() -> None:
    def make(
        start: int, end: int, available: bool = True, comments: str | None = None
    ) -> ScheduleInterval:
        return ScheduleInterval(
            at(11, start), at(11, end), available, IntervalKind.RECURRING, comments
        )

    merged = merge_intervals(
        [
            make(2, 4),
            make(0, 2),
            make(4, 6, available=False),
            make(6, 8, available=False, comments="work"),
            make(9, 10, available=False, comments="work"),
        ]
    )
    assert [(i.start.hour, i.end.hour) for i in merged] == [
        (0, 4),
        (4, 6),
        (6, 8),
        (9, 10),
    ]


def test_day_range_widens_to_whole_days() -> None:
    assert day_range(at(11, 18), at(12, 3)) == (at(11), at(13))
    assert day_range(at(11), at(12)) == (at(11), at(12))
    assert day_range(at(11, 18), at(11, 18)) == (at(11), at(12))


def test_day_range_across_dst_change() -> None:
    first, last = day_range(
        dt.datetime(2026, 10, 24, 12, tzinfo=AMS),
        dt.datetime(2026, 10, 25, 12, tzinfo=AMS),
    )
    assert last == dt.datetime(2026, 10, 26, tzinfo=AMS)
    assert last.utcoffset() == dt.timedelta(hours=1)
    assert first.utcoffset() == dt.timedelta(hours=2)


async def test_naive_times_are_refused(fsr: FireServiceRota) -> None:
    with pytest.raises(ValueError):
        await fsr.get_schedule(7, dt.datetime(2026, 12, 11), at(12))


# --- reading --------------------------------------------------------------


async def test_get_schedule_requests_whole_days_and_merges(
    fsr: FireServiceRota, api: FakeApi
) -> None:
    api.add(
        "GET",
        SCHEDULE,
        payload={
            "intervals": [
                interval("2026-12-11T00:00:00+01:00", "2026-12-11T18:00:00+01:00"),
                interval(
                    "2026-12-11T18:00:00+01:00",
                    "2026-12-12T00:00:00+01:00",
                    available=False,
                    exception=False,
                ),
                interval(
                    "2026-12-12T00:00:00+01:00",
                    "2026-12-12T07:00:00+01:00",
                    available=False,
                    exception=False,
                ),
                interval("2026-12-12T07:00:00+01:00", "2026-12-13T00:00:00+01:00"),
            ]
        },
    )

    intervals = await fsr.get_schedule(7, at(11, 20), at(12, 6))

    [request] = api.to("GET", SCHEDULE)
    # A + in the offset must arrive as a +, not as a space
    assert request.query == {
        "start_time": "2026-12-11T00:00:00+01:00",
        "end_time": "2026-12-13T00:00:00+01:00",
    }

    # Only the joined unavailable evening overlaps 20:00-06:00
    assert len(intervals) == 1
    assert intervals[0].start == at(11, 18)
    assert intervals[0].end == at(12, 7)
    assert intervals[0].available is False
    assert intervals[0].kind is IntervalKind.EXCEPTION


async def test_server_error_is_a_connection_error(
    fsr: FireServiceRota, api: FakeApi
) -> None:
    api.add("GET", SCHEDULE, status=500, payload={"error": "boom"})
    with pytest.raises(FireServiceRotaConnectionError) as err:
        await fsr.get_schedule(7, at(11), at(12))
    assert err.value.status == 500


async def test_timeout_is_a_connection_error(
    fsr: FireServiceRota, api: FakeApi
) -> None:
    api.add("GET", SCHEDULE, payload={"intervals": []}, delay=2)
    with pytest.raises(FireServiceRotaConnectionError) as err:
        await fsr.get_schedule(7, at(11), at(12))
    assert err.value.status is None


async def test_memberships_group_and_codes(fsr: FireServiceRota, api: FakeApi) -> None:
    api.add(
        "GET",
        f"{API}/users/current.json",
        payload={"id": 1, "memberships": [{"id": 7, "group_id": 3}]},
    )
    api.add("GET", f"{API}/groups/3", payload={"id": 3, "name": "Kazerne Noord"})
    api.add(
        "GET",
        f"{API}/availability_codes",
        payload=[
            {
                "id": 5,
                "name": "Vakantie",
                "short_code": "V",
                "html_color": "#ff0000",
                "available_for_crewing": False,
            }
        ],
    )

    assert await fsr.get_memberships() == [Membership(id=7, group_id=3)]
    assert (await fsr.get_group(3)).name == "Kazerne Noord"
    [code] = await fsr.get_availability_codes()
    assert (code.id, code.name, code.available_for_crewing) == (5, "Vakantie", False)


# --- writing --------------------------------------------------------------


async def test_set_availability_posts_exception(
    fsr: FireServiceRota, api: FakeApi
) -> None:
    api.add("POST", EXCEPTIONS, status=201, payload={"available": False})

    await fsr.set_availability(
        7, at(12, 14), at(12, 18), False, comments="Werk", availability_code_id=5
    )

    [request] = api.to("POST", EXCEPTIONS)
    assert request.headers["Authorization"] == "Bearer access-1"
    assert request.json == {
        "start_time": "2026-12-12T14:00:00+01:00",
        "end_time": "2026-12-12T18:00:00+01:00",
        "available": False,
        "ignore_schedule_warnings": False,
        "comments": "Werk",
        "availability_code_id": 5,
    }


async def test_clear_availability_sends_null(
    fsr: FireServiceRota, api: FakeApi
) -> None:
    api.add("POST", EXCEPTIONS, status=201, body="")

    assert await fsr.clear_availability(7, at(12, 14), at(12, 18)) == {}

    [request] = api.to("POST", EXCEPTIONS)
    assert request.json["available"] is None


async def test_schedule_warning_raises(fsr: FireServiceRota, api: FakeApi) -> None:
    api.add(
        "POST",
        EXCEPTIONS,
        status=422,
        payload={
            "error_code": 422,
            "message": "Understaffed",
            "schedule_warnings": {"understaffing": [{"skill": "driver"}]},
        },
    )
    with pytest.raises(
        FireServiceRotaScheduleWarningError, match="Understaffed"
    ) as err:
        await fsr.set_availability(7, at(12, 14), at(12, 18), False)
    assert err.value.status == 422
    assert err.value.schedule_warnings == {"understaffing": [{"skill": "driver"}]}


async def test_validation_error_raises_plain_error(
    fsr: FireServiceRota, api: FakeApi
) -> None:
    api.add(
        "POST",
        EXCEPTIONS,
        status=422,
        payload={
            "error_code": 422,
            "message": "Invalid",
            "validation_errors": {"end_time": ["is in the past"]},
        },
    )
    with pytest.raises(FireServiceRotaError) as err:
        await fsr.set_availability(7, at(12, 14), at(12, 18), False)
    assert type(err.value) is FireServiceRotaError
    assert err.value.status == 422
    assert "is in the past" in str(err.value)


async def test_end_before_start_is_refused(fsr: FireServiceRota) -> None:
    with pytest.raises(ValueError):
        await fsr.set_availability(7, at(12, 18), at(12, 14), False)


async def test_invalid_json_raises(fsr: FireServiceRota, api: FakeApi) -> None:
    api.add("GET", f"{API}/groups/3", body="<html>")
    with pytest.raises(FireServiceRotaError, match="Invalid response"):
        await fsr.get_group(3)
