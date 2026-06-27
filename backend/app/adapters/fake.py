"""FakeAdapter -- a simulated printer.

Double duty:
  * lets the whole app run with NO hardware (config type: "fake"), which is how
    the frontend and API are developed before any real printer is wired up;
  * is the basis for the manager unit tests.

It simulates a print job looping 0 -> 100%, supports pause/resume/stop (with
state-conflict guards, so e.g. pausing an idle printer raises like a real one),
and emits gently fluctuating temperatures.
"""
from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator

from app.adapters.base import BaseAdapter, StateConflictError
from app.models import Capability, PrinterState, PrinterStatus


class FakeAdapter(BaseAdapter):
    capabilities = frozenset({Capability.PAUSE, Capability.RESUME, Capability.STOP})

    def __init__(
        self,
        printer_id: str,
        name: str,
        *,
        job_name: str = "benchy.gcode",
        duration: int = 120,
        tick: float = 1.0,
        **_: object,
    ) -> None:
        super().__init__(printer_id, name)
        self.job_name = job_name
        self.duration = max(1, duration)
        self.tick = tick
        self._state = PrinterState.PRINTING
        self._progress = 0.0
        self._cancelled = False
        self._resume = asyncio.Event()
        self._resume.set()  # set == running

    # -- status helper ------------------------------------------------------

    def _status(self) -> PrinterStatus:
        printing = self._state == PrinterState.PRINTING
        remaining = int((1.0 - self._progress) * self.duration) if printing else None
        wobble = (int(self._progress * 100) % 5) * 0.1
        return PrinterStatus(
            printer_id=self.printer_id,
            name=self.name,
            state=self._state,
            capabilities=self.capabilities,
            progress=round(self._progress, 3) if self._state != PrinterState.IDLE else None,
            eta_seconds=remaining,
            current_job=self.job_name if self._state != PrinterState.IDLE else None,
            temps={
                "nozzle": (210.0 + wobble) if printing else 25.0,
                "bed": (60.0 + wobble) if printing else 24.0,
            },
            camera_stream=None,
        )

    # -- the stream ---------------------------------------------------------

    async def stream(self) -> AsyncIterator[PrinterStatus]:
        while True:
            if self._cancelled:
                self._cancelled = False
                self._progress = 0.0
                self._state = PrinterState.IDLE
                yield self._status()
                await asyncio.sleep(self.tick * 3)
                # Only auto-start a new job if nothing changed during the sleep.
                if self._state == PrinterState.IDLE:
                    self._state = PrinterState.PRINTING
                    self._resume.set()
                continue

            if self._state == PrinterState.PAUSED:
                yield self._status()
                await self._resume.wait()
                continue

            # printing
            self._progress = min(1.0, self._progress + 1.0 / self.duration)
            if self._progress >= 1.0:
                self._state = PrinterState.IDLE
                yield self._status()
                await asyncio.sleep(self.tick * 3)
                if self._state == PrinterState.IDLE and not self._cancelled:
                    self._progress = 0.0
                    self._state = PrinterState.PRINTING
                continue

            yield self._status()
            await asyncio.sleep(self.tick)

    # -- control ------------------------------------------------------------

    async def pause(self) -> None:
        self._require(Capability.PAUSE)
        if self._state != PrinterState.PRINTING:
            raise StateConflictError(f"{self.name}: can only pause while printing")
        self._state = PrinterState.PAUSED
        self._resume.clear()

    async def resume(self) -> None:
        self._require(Capability.RESUME)
        if self._state != PrinterState.PAUSED:
            raise StateConflictError(f"{self.name}: not paused")
        self._state = PrinterState.PRINTING
        self._resume.set()

    async def stop(self) -> None:
        self._require(Capability.STOP)
        if self._state not in (PrinterState.PRINTING, PrinterState.PAUSED):
            raise StateConflictError(f"{self.name}: no active print to stop")
        self._cancelled = True
        self._resume.set()  # unblock a paused stream so it can process the cancel
