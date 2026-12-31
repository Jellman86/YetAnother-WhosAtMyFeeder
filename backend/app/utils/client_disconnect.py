"""Stop work for a browser that has gone.

The server lets a request run to its end after its browser gave up on it, so a long history read
kept the database busy for nobody while the page that replaced it waited (#1390).
"""

import asyncio
from collections.abc import Coroutine
from typing import Any, TypeVar

import structlog
from fastapi import HTTPException, Request

log = structlog.get_logger()

T = TypeVar("T")

#: nginx's status for a client that closed its request. Only the log sees it.
CLIENT_CLOSED_REQUEST = 499


async def _client_gone(request: Request) -> None:
    """Return when the client closes the request.

    ``Request.is_disconnected`` asks without waiting, and that answer is lost behind the app's stacked
    middleware, so the message itself is waited for.
    """
    while (await request.receive())["type"] != "http.disconnect":
        pass


async def run_while_connected(request: Request, work: Coroutine[Any, Any, T]) -> T:
    """The result of ``work``, which is cancelled as soon as the client that asked for it is gone.

    For reads whose body has nothing to receive: it takes the request's remaining messages.
    """
    task = asyncio.create_task(work)
    gone = asyncio.create_task(_client_gone(request))
    try:
        await asyncio.wait({task, gone}, return_when=asyncio.FIRST_COMPLETED)
        if task.done() or gone.exception() is not None:
            # A request that cannot tell whether its client is there is simply answered.
            return await task
        log.info("Read stopped after the client disconnected", path=request.url.path)
        raise HTTPException(CLIENT_CLOSED_REQUEST, "The client closed the request")
    finally:
        task.cancel()
        gone.cancel()
        await asyncio.gather(task, gone, return_exceptions=True)
