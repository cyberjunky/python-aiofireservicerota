"""Asynchronous client for the FireServiceRota and BrandweerRooster API."""

from __future__ import annotations

import asyncio
import datetime as dt
import json
import logging
import time
from collections.abc import Callable
from typing import Any

import aiohttp

from .exceptions import (
    FireServiceRotaAuthenticationError,
    FireServiceRotaConnectionError,
    FireServiceRotaError,
    FireServiceRotaScheduleWarningError,
)
from .models import (
    AvailabilityCode,
    Group,
    Membership,
    ScheduleInterval,
    day_range,
    merge_intervals,
    require_aware,
)

_LOGGER = logging.getLogger(__package__)

BRANDWEERROOSTER = "www.brandweerrooster.nl"
FIRESERVICEROTA = "www.fireservicerota.co.uk"

# Refresh the access token this long before it expires
REFRESH_MARGIN = 60

type TokenCallback = Callable[[dict[str, Any]], None]


class FireServiceRota:
    """A client for one user of FireServiceRota or BrandweerRooster.

    Sign in once with login(), store the tokens it returns, and pass them as
    tokens the next time. The access token is refreshed when it expires; the
    new tokens are passed to on_tokens, so they can be stored again. on_tokens
    is called in the event loop and must not block.
    """

    def __init__(
        self,
        session: aiohttp.ClientSession,
        host: str = BRANDWEERROOSTER,
        *,
        tokens: dict[str, Any] | None = None,
        on_tokens: TokenCallback | None = None,
        request_timeout: float = 15.0,
    ) -> None:
        """Create a client.

        :param session: The aiohttp session to make requests with.
        :param host: The host name, such as www.brandweerrooster.nl or
            www.fireservicerota.co.uk, or a base URL with a scheme.
        :param tokens: The tokens from an earlier login() or refresh.
        :param on_tokens: Called with the new tokens after a login or refresh.
        :param request_timeout: Seconds to wait for a response.
        """
        self._session = session
        host = host.rstrip("/")
        self._base_url = host if "://" in host else f"https://{host}"
        self._tokens: dict[str, Any] | None = dict(tokens) if tokens else None
        self._on_tokens = on_tokens
        self._timeout = aiohttp.ClientTimeout(total=request_timeout)
        self._refresh_lock = asyncio.Lock()

    @property
    def tokens(self) -> dict[str, Any] | None:
        """The current tokens, to store."""
        return dict(self._tokens) if self._tokens else None

    # --- authentication ---------------------------------------------------

    async def login(self, username: str, password: str) -> dict[str, Any]:
        """Sign in with an email address and password.

        :return: The tokens. Store these, not the password.
        :raises FireServiceRotaAuthenticationError: wrong credentials.
        :raises FireServiceRotaConnectionError: no connection.
        """
        return await self._token_request(
            {"grant_type": "password", "username": username, "password": password}
        )

    async def refresh_tokens(self) -> dict[str, Any]:
        """Get a new access token with the refresh token.

        :return: The new tokens.
        :raises FireServiceRotaAuthenticationError: the refresh token no
            longer works; sign in again.
        :raises FireServiceRotaConnectionError: no connection.
        """
        if not self._tokens or not self._tokens.get("refresh_token"):
            raise FireServiceRotaAuthenticationError("Not signed in")
        return await self._token_request(
            {
                "grant_type": "refresh_token",
                "refresh_token": self._tokens["refresh_token"],
            }
        )

    async def _token_request(self, form: dict[str, str]) -> dict[str, Any]:
        """Request tokens; never log the form or the response."""
        action = f"{form['grant_type']} grant"
        try:
            async with self._session.post(
                f"{self._base_url}/oauth/token", data=form, timeout=self._timeout
            ) as response:
                status = response.status
                payload = await _read_json(response)
        except (TimeoutError, aiohttp.ClientError) as err:
            raise FireServiceRotaConnectionError(
                f"Could not connect for the {action}: {type(err).__name__}"
            ) from err

        error = payload.get("error") if isinstance(payload, dict) else None
        if status in (400, 401) and error in ("invalid_grant", "invalid_client"):
            raise FireServiceRotaAuthenticationError(
                "Invalid credentials or refresh token", status
            )
        if status >= 400 or not isinstance(payload, dict):
            # Only the error code: an auth response may carry credentials
            raise FireServiceRotaError(f"The {action} failed: {status} {error}", status)
        if "access_token" not in payload:
            raise FireServiceRotaError(f"The {action} returned no access token")

        payload.setdefault("created_at", int(time.time()))
        self._tokens = payload
        _LOGGER.debug("Obtained tokens with the %s", action)
        if self._on_tokens is not None:
            self._on_tokens(dict(payload))
        return dict(payload)

    def _expires_soon(self) -> bool:
        tokens = self._tokens or {}
        if "expires_in" not in tokens or "created_at" not in tokens:
            return False
        expires = float(tokens["created_at"]) + float(tokens["expires_in"])
        return expires - REFRESH_MARGIN < time.time()

    async def _refresh_once(self, used: str | None) -> None:
        """Refresh, unless another request already did while this one waited."""
        async with self._refresh_lock:
            current = (self._tokens or {}).get("access_token")
            if current is not None and current != used:
                return
            await self.refresh_tokens()

    # --- requests ---------------------------------------------------------

    async def _request(
        self,
        method: str,
        path: str,
        action: str,
        *,
        params: dict[str, str] | None = None,
        body: dict[str, Any] | None = None,
    ) -> Any:
        """Make an API request, refreshing the access token when needed."""
        if not self._tokens:
            raise FireServiceRotaAuthenticationError("Not signed in")
        if self._expires_soon():
            await self._refresh_once(self._tokens.get("access_token"))

        used = (self._tokens or {}).get("access_token")
        status, payload = await self._send(method, path, action, params, body)
        if status == 401:
            _LOGGER.debug("Access token refused; refreshing it")
            await self._refresh_once(used)
            status, payload = await self._send(method, path, action, params, body)
            if status == 401:
                raise FireServiceRotaAuthenticationError(
                    f"Not allowed to {action}", status
                )
        if status >= 400:
            raise _api_error(action, status, payload)
        return payload

    async def _send(
        self,
        method: str,
        path: str,
        action: str,
        params: dict[str, str] | None,
        body: dict[str, Any] | None,
    ) -> tuple[int, Any]:
        url = f"{self._base_url}/api/v2/{path}"
        token = (self._tokens or {}).get("access_token")
        _LOGGER.debug("%s %s to %s, params: %s", method, url, action, params)
        try:
            async with self._session.request(
                method,
                url,
                params=params,
                json=body,
                headers={"Authorization": f"Bearer {token}"},
                timeout=self._timeout,
            ) as response:
                payload = await _read_json(response)
                _LOGGER.debug("Response %s: %s", response.status, payload)
                return response.status, payload
        except (TimeoutError, aiohttp.ClientError) as err:
            raise FireServiceRotaConnectionError(
                f"Could not connect to {action}: {type(err).__name__}: {err}"
            ) from err

    # --- user and groups --------------------------------------------------

    async def get_current_user(self) -> dict[str, Any]:
        """The signed-in user, as the API returns it."""
        user: dict[str, Any] = await self._request(
            "GET", "users/current.json", "get the user"
        )
        return user

    async def get_memberships(self) -> list[Membership]:
        """The memberships of the user: one per station."""
        user = await self.get_current_user()
        return [Membership.from_api(m) for m in user.get("memberships") or []]

    async def get_group(self, group_id: int) -> Group:
        """A group, such as the station of a membership."""
        return Group.from_api(
            await self._request("GET", f"groups/{group_id}", "get a group")
        )

    async def get_availability_codes(self) -> list[AvailabilityCode]:
        """The availability codes (reasons) the user can choose from."""
        codes = await self._request(
            "GET", "availability_codes", "get the availability codes"
        )
        return [AvailabilityCode.from_api(code) for code in codes or []]

    # --- availability schedule --------------------------------------------

    async def get_schedule(
        self, membership_id: int, start: dt.datetime, end: dt.datetime
    ) -> list[ScheduleInterval]:
        """The availability of a membership between two times.

        :param start: Start of the period, with a time zone.
        :param end: End of the period, with a time zone.
        :return: The intervals that overlap the period, sorted, with
            neighbours of the same availability joined.
        """
        first, last = day_range(start, end)
        response = await self._request(
            "GET",
            f"memberships/{membership_id}/combined_schedule",
            "get the schedule",
            params={"start_time": first.isoformat(), "end_time": last.isoformat()},
        )
        intervals = merge_intervals(
            [ScheduleInterval.from_api(i) for i in response["intervals"]]
        )
        return [i for i in intervals if i.end > start and i.start < end]

    async def set_availability(
        self,
        membership_id: int,
        start: dt.datetime,
        end: dt.datetime,
        available: bool | None,
        *,
        comments: str | None = None,
        availability_code_id: int | None = None,
        ignore_schedule_warnings: bool = False,
    ) -> dict[str, Any]:
        """Make the user available or unavailable for one period.

        This creates a schedule exception, which takes precedence over the
        recurring schedule. Standby duty is not changed by it.

        :param available: True or False; None clears earlier exceptions in the
            period, so the recurring schedule applies again.
        :param comments: A comment shown with the period.
        :param availability_code_id: The reason, from get_availability_codes().
        :param ignore_schedule_warnings: Save even when the change leaves the
            station short of people. When False, such a change is refused with
            FireServiceRotaScheduleWarningError.
        :return: The schedule exception that was saved.
        """
        require_aware(start, end)
        if end <= start:
            raise ValueError("end must be after start")
        body: dict[str, Any] = {
            "start_time": start.isoformat(),
            "end_time": end.isoformat(),
            "available": available,
            "ignore_schedule_warnings": ignore_schedule_warnings,
        }
        if comments:
            body["comments"] = comments
        if availability_code_id is not None:
            body["availability_code_id"] = availability_code_id
        result = await self._request(
            "POST",
            f"memberships/{membership_id}/schedule_exceptions",
            "change the availability",
            body=body,
        )
        return result if isinstance(result, dict) else {}

    async def clear_availability(
        self,
        membership_id: int,
        start: dt.datetime,
        end: dt.datetime,
        *,
        ignore_schedule_warnings: bool = False,
    ) -> dict[str, Any]:
        """Remove the exceptions in a period: the recurring schedule applies.

        :param ignore_schedule_warnings: See set_availability().
        """
        return await self.set_availability(
            membership_id,
            start,
            end,
            None,
            ignore_schedule_warnings=ignore_schedule_warnings,
        )


async def _read_json(response: aiohttp.ClientResponse) -> Any:
    """The JSON body of a response; None when it is empty."""
    text = await response.text()
    if not text.strip():
        return None
    try:
        return json.loads(text)
    except ValueError as err:
        if response.ok:
            raise FireServiceRotaError(
                f"Invalid response: {response.status}", response.status
            ) from err
        return None


def _api_error(action: str, status: int, payload: Any) -> FireServiceRotaError:
    """The exception for a failed API request."""
    details = payload if isinstance(payload, dict) else {}
    message = str(details.get("message") or details.get("error") or "")
    if validation := details.get("validation_errors"):
        message = f"{message} {validation}".strip()
    text = f"Failed to {action}: {status}"
    if message:
        text = f"{text}: {message}"
    if status == 422 and details.get("schedule_warnings"):
        return FireServiceRotaScheduleWarningError(text, details["schedule_warnings"])
    if status >= 500:
        return FireServiceRotaConnectionError(text, status)
    return FireServiceRotaError(text, status)
