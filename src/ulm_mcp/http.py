"""Authenticated local-only Streamable HTTP. No key in endpoint URLs or logs."""
from __future__ import annotations

import hmac
from starlette.responses import Response


class LocalBearer:
    def __init__(self, app, token: str):
        self.app = app
        self.expected = token.encode("ascii")

    async def __call__(self, scope, receive, send):
        if scope["type"] == "http":
            auth = [value for name, value in scope["headers"] if name.lower() == b"authorization"]
            if len(auth) != 1 or not auth[0].lower().startswith(b"bearer ") or not hmac.compare_digest(
                    auth[0][7:], self.expected):
                denied = Response(status_code=401, headers={"WWW-Authenticate": "Bearer", "Cache-Control": "no-store"})
                await denied(scope, receive, send)
                return
        async def uncached(event):
            if scope["type"] == "http" and event["type"] == "http.response.start":
                headers = [(key, value) for key,value in event.get("headers", []) if key.lower() != b"cache-control"]
                event = {**event, "headers": [*headers, (b"cache-control", b"no-store")]}
            await send(event)
        await self.app(scope, receive, uncached)
