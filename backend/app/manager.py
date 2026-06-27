"""PrinterManager: owns the live state of the whole fleet.

Responsibilities:
  * run one supervised asyncio task per adapter (a dead adapter NEVER crashes
    the app -- it just shows OFFLINE and is retried with capped backoff);
  * keep an in-memory ``dict[printer_id, PrinterStatus]`` as the source of truth
    for reads (the dashboard never waits on the DB);
  * broadcast a status over the WebSocket hub ONLY when it meaningfully changes;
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
from app.models import Printer, PrinterEvent, PrinterState, PrinterStatus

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
        self._tasks: set[asyncio.Task[None]] = set()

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

    async def persist_registry(self) -> None:
        """Upsert a registry row per printer so the audit log's foreign key is
        satisfiable and phase-2 features have a table to build on."""
        try:
            async with async_session() as session:
                for pid, adapter in self._adapters.items():
                    if await session.get(Printer, pid) is None:
                        session.add(
                            Printer(id=pid, name=adapter.name, type=self._types.get(pid, ""))
                        )
                await session.commit()
        except Exception:  # pragma: no cover - registry persistence is best-effort
            log.exception("failed to persist printer registry")

    def start(self) -> None:
        """Launch one supervisor task per adapter. Call inside a running loop."""
        for adapter in self._adapters.values():
            task = asyncio.create_task(
                self._supervise(adapter), name=f"supervise:{adapter.printer_id}"
            )
            self._tasks.add(task)
            task.add_done_callback(self._tasks.discard)

    async def shutdown(self) -> None:
        for task in list(self._tasks):
            task.cancel()
        await asyncio.gather(*self._tasks, return_exceptions=True)
        for adapter in self._adapters.values():
            try:
                await adapter.aclose()
            except Exception:  # pragma: no cover - best-effort cleanup
                log.exception("error closing adapter %s", adapter.printer_id)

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
                raise  # let shutdown unwind us
            except Exception:
                log.exception("adapter %s stream failed; marking OFFLINE", pid)
            else:
                log.warning("adapter %s stream ended; will restart", pid)

            # Reached on error OR clean end: show OFFLINE and retry with backoff.
            self._update(adapter.offline_status("connection lost"))
            # Reset backoff only if the connection was stable for a while — a
            # printer that flaps after one status must not pin backoff at base.
            if loop.time() - started >= _STABLE_SECS:
                backoff = _BACKOFF_BASE
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, _BACKOFF_MAX)

    # -- state store + push-on-change --------------------------------------

    def _update(self, status: PrinterStatus) -> None:
        prev = self._state.get(status.printer_id)
        if not status.changed_from(prev):
            return
        self._state[status.printer_id] = status
        self.hub.broadcast({"type": "update", "printer": status.model_dump(mode="json")})

    # -- reads (in-memory, no DB round-trip) -------------------------------

    def list_statuses(self) -> list[PrinterStatus]:
        return list(self._state.values())

    def get_status(self, printer_id: str) -> PrinterStatus | None:
        return self._state.get(printer_id)

    def snapshot(self) -> list[dict]:
        """JSON-ready list of all current statuses (sent to a new WS client)."""
        return [s.model_dump(mode="json") for s in self._state.values()]

    # -- control -----------------------------------------------------------

    def has_printer(self, printer_id: str) -> bool:
        return printer_id in self._adapters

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
        """Append-only audit write on its own short-lived session (never the
        request-scoped one). Best-effort: a DB hiccup must not fail the action."""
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
