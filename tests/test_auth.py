"""Tests for signing in and refreshing tokens."""

from __future__ import annotations

import asyncio
import time
from typing import Any

import aiohttp
import pytest

from aiofireservicerota import (
    FireServiceRota,
    FireServiceRotaAuthenticationError,
    FireServiceRotaConnectionError,
    FireServiceRotaError,
)

from .conftest import API, TOKEN_PATH, FakeApi, tokens

USER = f"{API}/users/current.json"


async def test_login_returns_and_reports_tokens(
    session: aiohttp.ClientSession, api: FakeApi
) -> None:
    api.add("POST", TOKEN_PATH, payload=tokens())
    saved: list[dict[str, Any]] = []
    fsr = FireServiceRota(session, api.url, on_tokens=saved.append)

    result = await fsr.login("you@example.test", "secret")

    assert result["access_token"] == "access-1"
    assert saved == [result]
    assert fsr.tokens == result
    [request] = api.to("POST", TOKEN_PATH)
    # The password goes in the form body, never in the URL
    assert request.form == {
        "grant_type": "password",
        "username": "you@example.test",
        "password": "secret",
    }
    assert request.query == {}
    assert "Authorization" not in request.headers


@pytest.mark.parametrize("status", [400, 401])
async def test_login_wrong_password(
    session: aiohttp.ClientSession, api: FakeApi, status: int
) -> None:
    api.add("POST", TOKEN_PATH, status=status, payload={"error": "invalid_grant"})
    fsr = FireServiceRota(session, api.url)
    with pytest.raises(FireServiceRotaAuthenticationError):
        await fsr.login("you@example.test", "wrong")


async def test_login_server_error(session: aiohttp.ClientSession, api: FakeApi) -> None:
    api.add("POST", TOKEN_PATH, status=503, body="down")
    fsr = FireServiceRota(session, api.url)
    with pytest.raises(FireServiceRotaError) as err:
        await fsr.login("you@example.test", "secret")
    assert err.value.status == 503
    assert "secret" not in str(err.value)


async def test_login_no_connection(session: aiohttp.ClientSession) -> None:
    # Nothing listens on port 9 (discard) on the test machine
    fsr = FireServiceRota(session, "http://127.0.0.1:9", request_timeout=1)
    with pytest.raises(FireServiceRotaConnectionError):
        await fsr.login("you@example.test", "secret")


async def test_not_signed_in(session: aiohttp.ClientSession, api: FakeApi) -> None:
    fsr = FireServiceRota(session, api.url)
    with pytest.raises(FireServiceRotaAuthenticationError):
        await fsr.get_current_user()


async def test_refused_token_is_refreshed_and_retried(
    fsr: FireServiceRota, api: FakeApi, saved: list[dict[str, Any]]
) -> None:
    api.add("GET", USER, status=401, payload={"error": "token_expired"})
    api.add("GET", USER, payload={"id": 1, "memberships": []})
    api.add("POST", TOKEN_PATH, payload=tokens("access-2", "refresh-2"))

    assert await fsr.get_current_user() == {"id": 1, "memberships": []}

    [refresh] = api.to("POST", TOKEN_PATH)
    assert refresh.form == {"grant_type": "refresh_token", "refresh_token": "refresh-1"}
    first, second = api.to("GET", USER)
    assert first.headers["Authorization"] == "Bearer access-1"
    assert second.headers["Authorization"] == "Bearer access-2"
    assert [t["access_token"] for t in saved] == ["access-2"]


async def test_expiring_token_is_refreshed_first(
    session: aiohttp.ClientSession, api: FakeApi
) -> None:
    old = {**tokens(), "created_at": int(time.time()) - 1209600}
    fsr = FireServiceRota(session, api.url, tokens=old)
    api.add("POST", TOKEN_PATH, payload=tokens("access-2"))
    api.add("GET", USER, payload={"id": 1})

    await fsr.get_current_user()

    [request] = api.to("GET", USER)
    assert request.headers["Authorization"] == "Bearer access-2"


async def test_refresh_refused_raises_authentication_error(
    fsr: FireServiceRota, api: FakeApi
) -> None:
    api.add("GET", USER, status=401, payload={"error": "token_revoked"})
    api.add("POST", TOKEN_PATH, status=400, payload={"error": "invalid_grant"})
    with pytest.raises(FireServiceRotaAuthenticationError):
        await fsr.get_current_user()


async def test_still_refused_after_refresh(fsr: FireServiceRota, api: FakeApi) -> None:
    api.add("GET", USER, status=401, payload={"error": "token_invalid"})
    api.add("POST", TOKEN_PATH, payload=tokens("access-2"))
    with pytest.raises(FireServiceRotaAuthenticationError):
        await fsr.get_current_user()


async def test_concurrent_requests_refresh_once(
    fsr: FireServiceRota, api: FakeApi
) -> None:
    api.add("GET", USER, status=401, payload={"error": "token_expired"})
    api.add("GET", USER, status=401, payload={"error": "token_expired"})
    api.add("GET", USER, payload={"id": 1})
    api.add("POST", TOKEN_PATH, payload=tokens("access-2"), delay=0.05)

    await asyncio.gather(fsr.get_current_user(), fsr.get_current_user())

    assert len(api.to("POST", TOKEN_PATH)) == 1
