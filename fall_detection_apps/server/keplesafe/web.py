"""Small pieces both web apps share: Server-Sent Events, the request log the simulator page
shows, and FastAPI's telemetry switched off (nothing is ever sent anywhere)."""
from __future__ import annotations

import asyncio
import json
import time
from collections import deque
from collections.abc import AsyncIterator, Callable

from .clock import Clock, iso

NO_TELEMETRY = {"tracing": False, "metrics": False, "logs": False, "operation_spans": False, "auto_configure": False}
SSE_HEADERS = {"Cache-Control": "no-cache, no-transform", "X-Accel-Buffering": "no"}
PING_S = 15


def sse_format(event: str, data) -> str:
    return f"event: {event}\ndata: {json.dumps(data, ensure_ascii=False, separators=(',', ':'))}\n\n"


async def sse_events(queue: asyncio.Queue, first: list[tuple[str, dict]] | None = None,
                     on_close: Callable[[], None] | None = None, ping_s: float = PING_S) -> AsyncIterator[str]:
    """Sends `first`, then whatever arrives on the queue, with a ping every 15 s. A None on the
    queue ends the stream (the client reconnects by itself)."""
    try:
        yield ": connected\n\n"
        for event, data in first or ():
            yield sse_format(event, data)
        while True:
            try:
                item = await asyncio.wait_for(queue.get(), timeout=ping_s)
            except TimeoutError:
                yield sse_format("ping", {})
                continue
            if item is None:
                return
            yield sse_format(*item)
    finally:
        if on_close:
            on_close()


class RequestLog:
    """The last requests the public port received, for the simulator page. Never stores bodies,
    tokens or query strings."""

    def __init__(self, clock: Clock, maxlen: int = 150):
        self.clock = clock
        self.items: deque[dict] = deque(maxlen=maxlen)
        self.listeners: list[Callable[[], None]] = []
        self._seq = 0

    def add(self, item: dict) -> None:
        self._seq += 1
        self.items.append({"n": self._seq, "at": iso(self.clock.now()), **item})
        for listener in list(self.listeners):
            listener()


class RequestLogMiddleware:
    """Records method, path, status, time to first byte and the device of each request."""

    def __init__(self, app, log: RequestLog, skip_prefixes: tuple[str, ...] = ("/_expo", "/assets", "/favicon")):
        self.app, self.log, self.skip = app, log, skip_prefixes

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"].startswith(self.skip) or scope["method"] == "OPTIONS":
            await self.app(scope, receive, send)
            return
        start = time.perf_counter()

        async def send_and_record(message):
            if message["type"] == "http.response.start":
                state = scope.get("state") or {}
                client = scope.get("client") or ("?", 0)
                self.log.add({
                    "method": scope["method"],
                    "path": scope["path"],
                    "status": message["status"],
                    "ms": round((time.perf_counter() - start) * 1000, 1),
                    "device": state.get("device_id"),
                    "client": client[0],
                    "stream": scope["path"].endswith("/stream"),
                })
            await send(message)

        await self.app(scope, receive, send_and_record)
