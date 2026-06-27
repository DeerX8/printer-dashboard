"""MoonrakerAdapter — Elegoo Neptune 4 Max (Klipper + Moonraker).

Push-based: opens one WebSocket to ``ws://<host>:<port>/websocket``, subscribes
to print_stats / virtual_sdcard / heater_bed / extruder, and merges each
``notify_status_update`` DELTA (Moonraker sends only changed fields) into a
cached object map. Control (pause/resume/cancel) goes over plain HTTP POST.

Connection loss simply raises out of ``stream()``; the manager's supervisor
catches it, shows the printer OFFLINE, and retries with backoff. Re-subscribes
after a Klipper restart (the subscription does not survive one).

Verified against a real Neptune 4 Max: stock Elegoo firmware proxies Moonraker
behind nginx on port 80 (not the default 7125), no auth on the LAN.
"""
from __future__ import annotations

import json
import logging
from collections.abc import AsyncIterator

import httpx
import websockets

from app.adapters.base import (
    AdapterError,
    BaseAdapter,
    PrinterUnreachableError,
    StateConflictError,
)
from app.models import Capability, PrinterState, PrinterStatus

log = logging.getLogger(__name__)

# Moonraker print_stats.state -> normalized PrinterState.
_STATE_MAP: dict[str, PrinterState] = {
    "standby": PrinterState.IDLE,
    "printing": PrinterState.PRINTING,
    "paused": PrinterState.PAUSED,
    "complete": PrinterState.IDLE,
    "cancelled": PrinterState.IDLE,
    "error": PrinterState.ERROR,
}

_OBJECTS = ("print_stats", "virtual_sdcard", "heater_bed", "extruder")
_SUBSCRIBE_MSG = json.dumps(
    {
        "jsonrpc": "2.0",
        "method": "printer.objects.subscribe",
        "params": {"objects": {obj: None for obj in _OBJECTS}},
        "id": 1,
    }
)


class MoonrakerAdapter(BaseAdapter):
    capabilities = frozenset({Capability.PAUSE, Capability.RESUME, Capability.STOP})

    def __init__(
        self,
        printer_id: str,
        name: str,
        *,
        host: str,
        port: int = 7125,
        api_key: str | None = None,
        camera_stream: str | None = None,
        **_: object,
    ) -> None:
        super().__init__(printer_id, name)
        self.host = host
        self.port = int(port)
        self.api_key = api_key
        self._camera = camera_stream
        self._base = f"http://{host}:{self.port}"
        self._ws_url = f"ws://{host}:{self.port}/websocket"
        self._objs: dict[str, dict] = {}

    # -- HTTP control -------------------------------------------------------

    def _headers(self) -> dict[str, str]:
        return {"X-Api-Key": self.api_key} if self.api_key else {}

    async def _post(self, path: str) -> None:
        """POST a Moonraker print command, translating failures into domain
        errors the router maps to proper status codes (not a bare 500)."""
        try:
            resp = await self.http.post(f"{self._base}{path}", headers=self._headers())
            resp.raise_for_status()
        except httpx.HTTPStatusError as exc:
            code = exc.response.status_code
            if code in (400, 409):
                # Moonraker rejects an illegal command (e.g. pause while idle).
                raise StateConflictError(
                    f"{self.name}: Moonraker rejected the command (HTTP {code})"
                ) from exc
            raise AdapterError(f"{self.name}: Moonraker error (HTTP {code})") from exc
        except httpx.TransportError as exc:
            raise PrinterUnreachableError(f"{self.name}: printer unreachable") from exc

    async def pause(self) -> None:
        self._require(Capability.PAUSE)
        await self._post("/printer/print/pause")

    async def resume(self) -> None:
        self._require(Capability.RESUME)
        await self._post("/printer/print/resume")

    async def stop(self) -> None:
        self._require(Capability.STOP)
        await self._post("/printer/print/cancel")

    # -- live status stream -------------------------------------------------

    async def stream(self) -> AsyncIterator[PrinterStatus]:
        async with websockets.connect(self._ws_url, open_timeout=10, ping_interval=20) as ws:
            await ws.send(_SUBSCRIBE_MSG)
            self._objs = {}
            async for raw in ws:
                msg = json.loads(raw)
                method = msg.get("method")

                if "result" in msg and msg.get("id") == 1:
                    # initial (or re-)subscribe snapshot
                    self._merge(msg["result"].get("status", {}))
                    yield self._to_status()
                elif method == "notify_status_update":
                    if self._merge(msg["params"][0]):
                        yield self._to_status()
                elif method == "notify_klippy_ready":
                    # subscription does not survive a Klipper restart, and the
                    # cached objects are now stale — clear, then renew.
                    self._objs = {}
                    await ws.send(_SUBSCRIBE_MSG)
                elif method in ("notify_klippy_shutdown", "notify_klippy_disconnected"):
                    yield self._to_status(
                        force_state=PrinterState.ERROR,
                        message=method.replace("notify_klippy_", "Klipper "),
                    )
                # all other notifications (proc_stat, gcode_response, ...) ignored

    def _merge(self, status: dict) -> bool:
        """Merge a (partial) Moonraker status map into the cache. Returns True if
        any tracked object was present in this update."""
        changed = False
        for key in _OBJECTS:
            if key in status:
                self._objs.setdefault(key, {}).update(status[key])
                changed = True
        return changed

    def _to_status(
        self, force_state: PrinterState | None = None, message: str | None = None
    ) -> PrinterStatus:
        ps = self._objs.get("print_stats", {})
        vs = self._objs.get("virtual_sdcard", {})
        hb = self._objs.get("heater_bed", {})
        ex = self._objs.get("extruder", {})

        state = force_state or _STATE_MAP.get(ps.get("state", ""), PrinterState.IDLE)
        active = state in (PrinterState.PRINTING, PrinterState.PAUSED)

        progress = vs.get("progress")
        eta = None
        print_duration = ps.get("print_duration")
        if state == PrinterState.PRINTING and progress and progress > 0.01 and print_duration:
            eta = max(0, int(print_duration / progress - print_duration))

        info = ps.get("info") or {}
        temps: dict[str, float] = {}
        if "temperature" in ex:
            temps["nozzle"] = round(ex["temperature"], 1)
        if "temperature" in hb:
            temps["bed"] = round(hb["temperature"], 1)

        return PrinterStatus(
            printer_id=self.printer_id,
            name=self.name,
            state=state,
            capabilities=self.capabilities,
            progress=progress if active else None,
            eta_seconds=eta,
            current_job=(ps.get("filename") or None) if active else None,
            # Layer fields describe the active job — suppress them when idle, just
            # like progress/current_job (Moonraker keeps the last values after a
            # print completes).
            current_layer=info.get("current_layer") if active else None,
            total_layers=info.get("total_layer") if active else None,
            temps=temps,
            message=message or (ps.get("message") or None),
            camera_stream=self._camera,
        )
