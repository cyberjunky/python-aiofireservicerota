"""Fixtures: a fake FireServiceRota API on a local HTTP server."""

from __future__ import annotations

import asyncio
import json
import time
from collections.abc import AsyncGenerator
from dataclasses import dataclass, field
from typing import Any

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from aiofireservicerota import FireServiceRota

TOKEN_PATH = "/oauth/token"
API = "/api/v2"


def tokens(access: str = "access-1", refresh: str = "refresh-1") -> dict[str, Any]:
    return {
        "access_token": access,
        "refresh_token": refresh,
        "token_type": "Bearer",
        "expires_in": 1209600,
        "created_at": int(time.time()),
    }


@dataclass
class Request:
    """A request the fake API received."""

    method: str
    path: str
    query: dict[str, str]
    headers: dict[str, str]
    form: dict[str, str]
    json: Any


@dataclass
class Reply:
    status: int = 200
    payload: Any = None
    body: str | None = None
    delay: float = 0


@dataclass
class FakeApi:
    """Answers each request with the next reply added for its method and path."""

    url: str = ""
    replies: dict[tuple[str, str], list[Reply]] = field(default_factory=dict)
    requests: list[Request] = field(default_factory=list)

    def add(
        self,
        method: str,
        path: str,
        *,
        status: int = 200,
        payload: Any = None,
        body: str | None = None,
        delay: float = 0,
    ) -> None:
        """Add a reply; the last reply for a path is repeated."""
        self.replies.setdefault((method, path), []).append(
            Reply(status, payload, body, delay)
        )

    def to(self, method: str, path: str) -> list[Request]:
        """The requests received for a method and path."""
        return [r for r in self.requests if r.method == method and r.path == path]

    async def handle(self, request: web.Request) -> web.Response:
        text = await request.text()
        form: dict[str, str] = {}
        body: Any = None
        if request.content_type == "application/x-www-form-urlencoded":
            form = {k: str(v) for k, v in (await request.post()).items()}
        elif text:
            body = json.loads(text)
        self.requests.append(
            Request(
                request.method,
                request.path,
                dict(request.query),
                dict(request.headers),
                form,
                body,
            )
        )
        queue = self.replies.get((request.method, request.path))
        if not queue:
            return web.json_response({"error": "not found"}, status=404)
        reply = queue.pop(0) if len(queue) > 1 else queue[0]
        if reply.delay:
            await asyncio.sleep(reply.delay)
        if reply.body is not None:
            return web.Response(status=reply.status, text=reply.body)
        return web.json_response(reply.payload, status=reply.status)


@pytest.fixture
async def api() -> AsyncGenerator[FakeApi]:
    fake = FakeApi()
    app = web.Application()
    app.router.add_route("*", "/{tail:.*}", fake.handle)
    server = TestServer(app)
    await server.start_server()
    fake.url = str(server.make_url("")).rstrip("/")
    yield fake
    await server.close()


@pytest.fixture
async def session() -> AsyncGenerator[aiohttp.ClientSession]:
    async with aiohttp.ClientSession() as client_session:
        yield client_session


@pytest.fixture
def saved() -> list[dict[str, Any]]:
    """The tokens passed to on_tokens."""
    return []


@pytest.fixture
def fsr(
    session: aiohttp.ClientSession, api: FakeApi, saved: list[dict[str, Any]]
) -> FireServiceRota:
    """A client that is signed in."""
    return FireServiceRota(
        session,
        api.url,
        tokens=tokens(),
        on_tokens=saved.append,
        request_timeout=1,
    )
