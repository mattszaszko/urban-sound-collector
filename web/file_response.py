"""File downloads that stay valid while the collector is still appending."""

from __future__ import annotations

from starlette.datastructures import Headers
from starlette.responses import FileResponse
from starlette.types import Message, Receive, Scope, Send


class SnapshotFileResponse(FileResponse):
    """Serve a file up to the size it had when the request started.

    ``FileResponse`` announces the current size as Content-Length but then reads
    to the end of the file. If a recording grew in the meantime, that is more
    than announced, and uvicorn aborts the connection on the last chunk: the
    browser reports a network error. Anything past the announced length is
    dropped here; it is simply part of the next download.
    """

    async def __call__(self, scope: Scope, receive: Receive, send: Send) -> None:
        remaining: int | None = None
        finished = False

        async def send_capped(message: Message) -> None:
            nonlocal remaining, finished
            if message["type"] == "http.response.start":
                length = Headers(raw=message["headers"]).get("content-length")
                remaining = int(length) if length is not None else None
            elif message["type"] == "http.response.body" and remaining is not None:
                if finished:
                    return
                body = message.get("body", b"")[:remaining]
                remaining -= len(body)
                more_body = message.get("more_body", False) and remaining > 0
                finished = not more_body
                message = {**message, "body": body, "more_body": more_body}
            await send(message)

        await super().__call__(scope, receive, send_capped)
