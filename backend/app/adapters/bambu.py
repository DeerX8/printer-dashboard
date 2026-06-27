"""BambuAdapter — Bambu Lab P2S (LAN/Developer mode) over MQTT.

Built on the bambulabs-api library (synchronous; paho-mqtt keeps a local state
dict updated by a background thread). connect() and the getters run via
asyncio.to_thread so the event loop never blocks; we poll on an interval.
Camera is the LAN-only RTSPS feed, served by go2rtc (camera_stream).

Requires LAN/Developer mode and three params: host (ip), serial, access_code.
The bambulabs-api import is lazy, so a missing library only affects Bambu
printers — never the rest of the fleet.

NOT yet verified on hardware (pending a P2S in LAN mode). The API method names
were confirmed against bambulabs-api 2.6.x; the remaining-time UNITS and exact
state strings still need a live check (see TODOs).
"""
from __future__ import annotations

import asyncio
import logging
from collections.abc import AsyncIterator
from typing import Any

from app.adapters.base import AdapterError, BaseAdapter, PrinterUnreachableError
from app.models import Capability, PrinterState, PrinterStatus

log = logging.getLogger(__name__)

# Bambu gcode_state -> normalized state.
_STATE_MAP: dict[str, PrinterState] = {
    "IDLE": PrinterState.IDLE,
    "PREPARE": PrinterState.PRINTING,
    "RUNNING": PrinterState.PRINTING,
    "PAUSE": PrinterState.PAUSED,
    "FINISH": PrinterState.IDLE,
    "FAILED": PrinterState.ERROR,
    "UNKNOWN": PrinterState.IDLE,
}


class BambuAdapter(BaseAdapter):
    capabilities = frozenset({Capability.PAUSE, Capability.RESUME, Capability.STOP})

    def __init__(
        self,
        printer_id: str,
        name: str,
        *,
        host: str,
        serial: str,
        access_code: str,
        camera_stream: str | None = None,
        poll_interval: float = 2.0,
        **_: object,
    ) -> None:
        super().__init__(printer_id, name)
        self.host = host
        self.serial = serial
        self.access_code = access_code
        self._camera = camera_stream
        self._poll = poll_interval
        self._printer: Any = None

    # -- library bridge (lazy import keeps it optional) ---------------------

    def _make_printer(self) -> Any:
        try:
            import bambulabs_api as bl
        except ImportError as exc:  # pragma: no cover - depends on env
            raise AdapterError(f"{self.name}: bambulabs-api is not installed") from exc
        return bl.Printer(self.host, self.access_code, self.serial)

    @staticmethod
    def _is_ready(printer: Any) -> bool:
        for probe in ("mqtt_client_ready", "mqtt_client_connected"):
            try:
                if bool(getattr(printer, probe)()):
                    return True
            except Exception:
                pass
        return False

    @staticmethod
    def _read(printer: Any) -> dict:
        def safe(fn_name: str) -> Any:
            try:
                return getattr(printer, fn_name)()
            except Exception:
                return None

        return {
            "state": safe("get_state"),
            "percentage": safe("get_percentage"),
            "remaining": safe("get_time"),
            "current_layer": safe("current_layer_num"),
            "total_layers": safe("total_layer_num"),
            "nozzle": safe("get_nozzle_temperature"),
            "bed": safe("get_bed_temperature"),
            "chamber": safe("get_chamber_temperature"),
            "job": safe("subtask_name") or safe("get_file_name"),
        }

    # -- live status stream -------------------------------------------------

    async def stream(self) -> AsyncIterator[PrinterStatus]:
        printer = await asyncio.to_thread(self._make_printer)
        self._printer = printer
        await asyncio.to_thread(printer.connect)
        try:
            for _ in range(15):
                if await asyncio.to_thread(self._is_ready, printer):
                    break
                await asyncio.sleep(1)
            else:
                raise PrinterUnreachableError(f"{self.name}: MQTT did not become ready")

            while True:
                values = await asyncio.to_thread(self._read, printer)
                yield self._to_status(values)
                await asyncio.sleep(self._poll)
        finally:
            try:
                await asyncio.to_thread(printer.disconnect)
            except Exception:  # pragma: no cover - best-effort cleanup
                pass
            self._printer = None

    def _to_status(self, v: dict) -> PrinterStatus:
        raw = str(v.get("state") or "").split(".")[-1].upper()  # "GcodeState.RUNNING" -> "RUNNING"
        state = _STATE_MAP.get(raw, PrinterState.IDLE)
        active = state in (PrinterState.PRINTING, PrinterState.PAUSED)

        pct = v.get("percentage")
        progress = None
        if active and isinstance(pct, (int, float)):
            progress = max(0.0, min(1.0, pct / 100.0))

        temps: dict[str, float] = {}
        for label in ("nozzle", "bed", "chamber"):
            t = v.get(label)
            if isinstance(t, (int, float)) and t > 0:
                temps[label] = round(float(t), 1)

        eta = None
        rem = v.get("remaining")
        if active and isinstance(rem, (int, float)) and rem > 0:
            eta = int(rem * 60)  # TODO: confirm get_time() units (minutes vs seconds) on hardware

        return PrinterStatus(
            printer_id=self.printer_id,
            name=self.name,
            state=state,
            capabilities=self.capabilities,
            progress=progress,
            eta_seconds=eta,
            current_job=(v.get("job") or None) if active else None,
            current_layer=v.get("current_layer") if active else None,
            total_layers=v.get("total_layers") if active else None,
            temps=temps,
            camera_stream=self._camera,
        )

    # -- control ------------------------------------------------------------

    async def _control(self, method_name: str) -> None:
        printer = self._printer
        if printer is None:
            raise PrinterUnreachableError(f"{self.name}: not connected")
        await asyncio.to_thread(getattr(printer, method_name))

    async def pause(self) -> None:
        self._require(Capability.PAUSE)
        await self._control("pause_print")

    async def resume(self) -> None:
        self._require(Capability.RESUME)
        await self._control("resume_print")

    async def stop(self) -> None:
        self._require(Capability.STOP)
        await self._control("stop_print")
