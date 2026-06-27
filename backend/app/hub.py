"""WebSocket broadcast hub.

Each connected client gets its OWN bounded queue. ``broadcast()`` only enqueues
(never awaits a socket), so one slow or half-open browser can never stall the
fan-out to the others. Each connection runs its own writer loop that drains its
queue. On overflow we drop the oldest message for that client only.
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any

from fastapi import WebSocket

log = logging.getLogger(__name__)


class Hub:
    def __init__(self, maxsize: int = 128) -> None:
        self._clients: dict[WebSocket, asyncio.Queue[dict[str, Any]]] = {}
        self._maxsize = maxsize

    async def register(self, ws: WebSocket) -> asyncio.Queue[dict[str, Any]]:
        """Accept the socket and allocate its queue."""
        await ws.accept()
        q: asyncio.Queue[dict[str, Any]] = asyncio.Queue(maxsize=self._maxsize)
        self._clients[ws] = q
        log.info("ws client connected (%d total)", len(self._clients))
        return q

    def unregister(self, ws: WebSocket) -> None:
        self._clients.pop(ws, None)
        log.info("ws client disconnected (%d total)", len(self._clients))

    def broadcast(self, message: dict[str, Any]) -> None:
        """Enqueue ``message`` for every client. Non-blocking; drops the oldest
        message for any client whose queue is full."""
        for ws, q in list(self._clients.items()):  # copy: writers mutate the dict
            if q.full():
                try:
                    q.get_nowait()  # drop oldest for this slow client
                except asyncio.QueueEmpty:
                    pass
            try:
                q.put_nowait(message)
            except asyncio.QueueFull:  # pragma: no cover - race with a drain
                pass

    @property
    def client_count(self) -> int:
        return len(self._clients)
