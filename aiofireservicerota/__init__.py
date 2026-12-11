"""Asynchronous Python client for FireServiceRota and BrandweerRooster."""

from .client import BRANDWEERROOSTER, FIRESERVICEROTA, FireServiceRota
from .exceptions import (
    FireServiceRotaAuthenticationError,
    FireServiceRotaConnectionError,
    FireServiceRotaError,
    FireServiceRotaScheduleWarningError,
)
from .models import (
    AvailabilityCode,
    Group,
    IntervalKind,
    Membership,
    ScheduleInterval,
)

__all__ = [
    "BRANDWEERROOSTER",
    "FIRESERVICEROTA",
    "AvailabilityCode",
    "FireServiceRota",
    "FireServiceRotaAuthenticationError",
    "FireServiceRotaConnectionError",
    "FireServiceRotaError",
    "FireServiceRotaScheduleWarningError",
    "Group",
    "IntervalKind",
    "Membership",
    "ScheduleInterval",
]
