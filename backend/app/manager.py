"""PrinterManager: owns the live state of the whole fleet.

Responsibilities:
  * run one supervised asyncio task per adapter (a dead adapter NEVER crashes
    the app -- it just shows OFFLINE and is retried with capped backoff);
  * keep an in-memory ``dict[printer_id, PrinterStatus]`` as the source of truth
    for reads (the dashboard never waits on the DB);
  * broadcast a status over the WebSocket hub ONLY when it meaningfully changes;
  * add/remove printers AT RUNTIME (driven by the Settings UI), not just at boot;
  * route control actions (pause/resume/stop) to the right adapter and append an
    audit row to the DB.
"""
from __future__ import annotations

import asyncio
import json
import logging

from app.adapters.base import PrinterAdapter
from app.db import async_session
from app.hub import Hub
from app.models import PrinterEvent, PrinterState, PrinterStatus

log = logging.getLogger(__name__)

_BACKOFF_BASE = 2.0
_BACKOFF_MAX = 60.0
# A stream must stay healthy this long before its reconnect backoff resets,
# so a fast-flapping printer keeps escalating toward _BACKOFF_MAX.
_STABLE_SECS = 30.0


class PrinterManager:
    def __init__(self, hub: Hub) -> None:
        self.hub = hub
        self._adapters: dict[str, PrinterAdapter] = {}
        self._types: dict[str, str] = {}
        self._state: dict[str, PrinterStatus] = {}
        self._tasks: dict[str, asyncio.Task[None]] = {}

    # -- registration -------------------------------------------------------

    def add_adapter(self, adapter: PrinterAdapter, ptype: str = "") -> None:
        """Register an adapter and seed it as OFFLINE so it shows up at once."""
        self._adapters[adapter.printer_id] = adapter
        self._types[adapter.printer_id] = ptype
        self._state[adapter.printer_id] = PrinterStatus(
            printer_id=adapter.printer_id,
            name=adapter.name,
            state=PrinterState.OFFLINE,
            capabilities=adapter.capabilities,
        )

    def _spawn(self, adapter: PrinterAdapter) -> None:
        pid = adapter.printer_id
        task = asyncio.create_task(self._supervise(adapter), name=f"supervise:{pid}")
        self._tasks[pid] = task

        def _done(t: asyncio.Task, pid: str = pid) -> None:
            if self._tasks.get(pid) is t:
                self._tasks.pop(pid, None)

        task.add_done_callback(_done)

    def start(self) -> None:
        """Launch a supervisor task per registered adapter not already running."""
        for adapter in self._adapters.values():
            if adapter.printer_id not in self._tasks:
                self._spawn(adapter)

    async def shutdown(self) -> None:
        for task in list(self._tasks.values()):
            task.cancel()
        await asyncio.gather(*self._tasks.values(), return_exceptions=True)
        for adapter in self._adapters.values():
            try:
                await adapter.aclose()
            except Exception:  # pragma: no cover - best-effort cleanup
                log.exception("error closing adapter %s", adapter.printer_id)

    # -- runtime CRUD (Settings UI) ----------------------------------------

    def has_printer(self, printer_id: str) -> bool:
        return printer_id in self._adapters

    async def add_printer(self, adapter: PrinterAdapter, ptype: str = "") -> None:
        """Add a printer while the app is running and start streaming it."""
        self.add_adapter(adapter, ptype)
        self._spawn(adapter)
        self._broadcast(self._state[adapter.printer_id])
        log.info("printer %s added at runtime", adapter.printer_id)

    async def remove_printer(self, printer_id: str) -> None:
        """Stop and remove a printer while the app is running."""
        task = self._tasks.pop(printer_id, None)
        if task is not None:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)
        adapter = self._adapters.pop(printer_id, None)
        self._state.pop(printer_id, None)
        self._types.pop(printer_id, None)
        if adapter is not None:
            try:
                await adapter.aclose()
            except Exception:  # pragma: no cover - best-effort cleanup
                log.exception("error closing adapter %s", printer_id)
        self.hub.broadcast({"type": "remove", "printer_id": printer_id})
        log.info("printer %s removed at runtime", printer_id)

    # -- the never-crash supervisor ----------------------------------------

    async def _supervise(self, adapter: PrinterAdapter) -> None:
        pid = adapter.printer_id
        loop = asyncio.get_running_loop()
        backoff = _BACKOFF_BASE
        while True:
            started = loop.time()
            try:
                async for status in adapter.stream():
                    self._update(status)
            except asyncio.CancelledError:
                raise  # let shutdown / remove unwind us
            except Exception:
                log.exception("adapter %s stream failed; marking OFFLINE", pid)
            else:
                log.warning("adapter %s stream ended; will restart", pid)

            self._update(adapter.offline_status("connection lost"))
            if loop.time() - started >= _STABLE_SECS:
                backoff = _BACKOFF_BASE
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, _BACKOFF_MAX)

    # -- state store + push-on-change --------------------------------------

    def _broadcast(self, status: PrinterStatus) -> None:
        self.hub.broadcast({"type": "update", "printer": status.model_dump(mode="json")})

    def _update(self, status: PrinterStatus) -> None:
        prev = self._state.get(status.printer_id)
        if not status.changed_from(prev):
            return
        self._state[status.printer_id] = status
        self._broadcast(status)

    # -- reads (in-memory, no DB round-trip) -------------------------------

    def list_statuses(self) -> list[PrinterStatus]:
        return list(self._state.values())

    def get_status(self, printer_id: str) -> PrinterStatus | None:
        return self._state.get(printer_id)

    def snapshot(self) -> list[dict]:
        """JSON-ready list of all current statuses (sent to a new WS client)."""
        return [s.model_dump(mode="json") for s in self._state.values()]

    # -- control -----------------------------------------------------------

    async def control(self, printer_id: str, action: str) -> None:
        """Run a control action ('pause'|'resume'|'stop') on a printer.

        Raises KeyError if unknown (router -> 404). The adapter may raise
        CapabilityError (-> 422), StateConflictError (-> 409),
        PrinterUnreachableError (-> 503), or AdapterError (-> 502). On success an
        audit event is appended.
        """
        adapter = self._adapters.get(printer_id)
        if adapter is None:
            raise KeyError(printer_id)
        method = getattr(adapter, action)
        await method()
        await self._record_event(printer_id, action, {})

    async def _record_event(self, printer_id: str, event_type: str, payload: dict) -> None:
        """Append-only audit write on its own short-lived session. Best-effort."""
        try:
            async with async_session() as session:
                session.add(
                    PrinterEvent(
                        printer_id=printer_id,
                        event_type=event_type,
                        payload=json.dumps(payload),
                    )
                )
                await session.commit()
        except Exception:  # pragma: no cover - audit is best-effort
            log.exception("failed to record event %s for %s", event_type, printer_id)
