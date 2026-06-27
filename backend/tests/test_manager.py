"""Unit tests for PrinterManager: push-on-change, adapter isolation, control."""
import asyncio
from collections.abc import AsyncIterator

import pytest
from sqlalchemy import select

from app.adapters.base import BaseAdapter, CapabilityError, StateConflictError
from app.adapters.fake import FakeAdapter
from app.db import async_session
from app.manager import PrinterManager
from app.models import Capability, PrinterEvent, PrinterState, PrinterStatus


class RecordingHub:
    """Stand-in for the WS hub that just records broadcast payloads."""

    def __init__(self) -> None:
        self.messages: list[dict] = []

    def broadcast(self, msg: dict) -> None:
        self.messages.append(msg)

    def printers(self) -> list[dict]:
        """The printer payloads from recorded {'type':'update','printer':...} frames."""
        return [m["printer"] for m in self.messages if m.get("type") == "update"]


def _status(pid: str, name: str, state: PrinterState, progress: float | None = None) -> PrinterStatus:
    return PrinterStatus(printer_id=pid, name=name, state=state, progress=progress)


class ScriptedAdapter(BaseAdapter):
    """Yields a fixed list of statuses, then hangs (so the stream never ends)."""

    capabilities = frozenset({Capability.PAUSE})

    def __init__(self, pid: str, name: str, items: list[PrinterStatus]) -> None:
        super().__init__(pid, name)
        self._items = items

    async def stream(self) -> AsyncIterator[PrinterStatus]:
        for s in self._items:
            yield s
        await asyncio.Event().wait()  # hang -> stream does not end/restart


class BoomAdapter(BaseAdapter):
    """An adapter whose stream raises immediately. capabilities = empty."""

    capabilities = frozenset()

    async def stream(self) -> AsyncIterator[PrinterStatus]:
        raise RuntimeError("boom")
        yield  # pragma: no cover - marks this function an async generator


async def _wait_for(predicate, timeout: float = 2.0) -> None:
    async def loop() -> None:
        while not predicate():
            await asyncio.sleep(0.02)

    await asyncio.wait_for(loop(), timeout)


async def test_push_on_change_dedupes():
    hub = RecordingHub()
    mgr = PrinterManager(hub)
    items = [
        _status("p1", "P1", PrinterState.PRINTING, 0.1),
        _status("p1", "P1", PrinterState.PRINTING, 0.1),  # identical -> no broadcast
        _status("p1", "P1", PrinterState.PRINTING, 0.2),
    ]
    mgr.add_adapter(ScriptedAdapter("p1", "P1", items))
    mgr.start()
    try:
        await _wait_for(lambda: len(hub.printers()) >= 2)
        await asyncio.sleep(0.1)  # let any stray duplicate broadcast surface
        assert [p["progress"] for p in hub.printers()] == [0.1, 0.2]
    finally:
        await mgr.shutdown()


async def test_failing_adapter_is_isolated():
    hub = RecordingHub()
    mgr = PrinterManager(hub)
    mgr.add_adapter(BoomAdapter("boom", "Boom"))
    mgr.add_adapter(ScriptedAdapter("ok", "OK", [_status("ok", "OK", PrinterState.PRINTING, 0.5)]))
    mgr.start()
    try:
        # The throwing adapter becomes OFFLINE; the app and the other adapter live on.
        await _wait_for(lambda: mgr.get_status("boom").state == PrinterState.OFFLINE)
        await _wait_for(lambda: any(p["printer_id"] == "ok" for p in hub.printers()))
        assert mgr.get_status("ok").state == PrinterState.PRINTING
    finally:
        await mgr.shutdown()


async def test_control_capability_and_audit():
    hub = RecordingHub()
    mgr = PrinterManager(hub)
    mgr.add_adapter(FakeAdapter("f1", "Fake", duration=10, tick=0.01))
    mgr.add_adapter(BoomAdapter("cam", "Cam"))  # capabilities = frozenset()
    mgr.start()
    try:
        # camera-only / no capability -> CapabilityError (router maps to 422)
        with pytest.raises(CapabilityError):
            await mgr.control("cam", "pause")
        # unknown printer -> KeyError (router maps to 404)
        with pytest.raises(KeyError):
            await mgr.control("nope", "pause")
        # supported action succeeds and writes an audit event
        await mgr.control("f1", "pause")
        async with async_session() as session:
            rows = (
                await session.execute(
                    select(PrinterEvent).where(PrinterEvent.printer_id == "f1")
                )
            ).scalars().all()
        assert any(r.event_type == "pause" for r in rows)
    finally:
        await mgr.shutdown()


async def test_fake_state_conflict_when_idle():
    # pausing an idle printer raises StateConflictError (router maps to 409)
    adapter = FakeAdapter("f", "F")
    adapter._state = PrinterState.IDLE
    with pytest.raises(StateConflictError):
        await adapter.pause()


async def test_runtime_add_and_remove():
    hub = RecordingHub()
    mgr = PrinterManager(hub)
    mgr.start()  # start with no printers
    try:
        await mgr.add_printer(FakeAdapter("rt", "Runtime", duration=10, tick=0.01), ptype="fake")
        assert mgr.has_printer("rt")
        await _wait_for(lambda: mgr.get_status("rt").state == PrinterState.PRINTING)

        await mgr.remove_printer("rt")
        assert not mgr.has_printer("rt")
        assert mgr.get_status("rt") is None
        assert any(
            m.get("type") == "remove" and m.get("printer_id") == "rt" for m in hub.messages
        )
    finally:
        await mgr.shutdown()
