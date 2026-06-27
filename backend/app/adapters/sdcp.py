"""SdcpAdapter — Elegoo Centauri Carbon (SDCP v3, JSON over WebSocket).

Flow (verified against a real Centauri Carbon, firmware V1.4.46):
  1. UDP discovery: send "M99999" to <host>:3000 -> JSON with the MainboardID
     (required in every command).
  2. Open ws://<host>:3030/websocket.
  3. Send Cmd 0 (request status) periodically; the printer replies with an ack
     and pushes a status object on topic sdcp/status/<id>.
Control (pause/resume/stop) goes over the SAME WebSocket via Cmd codes.

NOTE: SDCP Cmd codes and PrintInfo.Status values are per-printer/firmware. The
status mapping below was confirmed on the Centauri Carbon (idle=0); the control
codes (pause=129, resume=131, stop=130) come from FDM reverse-engineering and
MUST be confirmed on a throwaway print before relying on them.
"""
from __future__ import annotations

import asyncio
import json
import logging
import socket
import time
import uuid
from collections.abc import AsyncIterator

import websockets

from app.adapters.base import BaseAdapter, PrinterUnreachableError
from app.models import Capability, PrinterState, PrinterStatus

log = logging.getLogger(__name__)

# PrintInfo.Status (FDM) -> normalized state. Default unknown -> IDLE.
_SDCP_STATE: dict[int, PrinterState] = {
    0: PrinterState.IDLE,
    5: PrinterState.PAUSED,    # pausing
    8: PrinterState.PRINTING,  # preparing
    9: PrinterState.PRINTING,  # starting
    10: PrinterState.PAUSED,   # paused
    13: PrinterState.PRINTING, # printing
    20: PrinterState.PRINTING, # resuming
}

_CMD_STATUS = 0
_CMD_PAUSE = 129
_CMD_RESUME = 131
_CMD_STOP = 130
_CMD_ENABLE_VIDEO = 386  # {"Enable": 1} -> starts the built-in MJPEG at :3031/video

_DISCOVERY_PORT = 3000
_WS_PORT = 3030


class SdcpAdapter(BaseAdapter):
    capabilities = frozenset({Capability.PAUSE, Capability.RESUME, Capability.STOP})

    def __init__(
        self,
        printer_id: str,
        name: str,
        *,
        host: str,
        mainboard_id: str | None = None,
        camera_stream: str | None = None,
        poll_interval: float = 2.0,
        **_: object,
    ) -> None:
        super().__init__(printer_id, name)
        self.host = host
        self._mainboard_id = mainboard_id
        self._camera = camera_stream
        self._poll = poll_interval
        self._ws: websockets.WebSocketClientProtocol | None = None
        self._send_lock = asyncio.Lock()

    # -- discovery ----------------------------------------------------------

    async def _discover(self) -> str:
        """UDP-discover the MainboardID (blocking socket run off the loop)."""

        def _disc() -> dict:
            sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
            sock.setsockopt(socket.SOL_SOCKET, socket.SO_BROADCAST, 1)
            sock.settimeout(3)
            try:
                sock.sendto(b"M99999", (self.host, _DISCOVERY_PORT))
                data, _ = sock.recvfrom(8192)
                return json.loads(data.decode(errors="replace"))
            finally:
                sock.close()

        info = await asyncio.to_thread(_disc)
        mbid = info.get("Data", {}).get("MainboardID")
        if not mbid:
            raise PrinterUnreachableError(f"{self.name}: discovery returned no MainboardID")
        return mbid

    # -- command envelope ---------------------------------------------------

    def _cmd(self, cmd: int, data: dict | None = None) -> str:
        return json.dumps(
            {
                "Id": str(uuid.uuid4()),
                "Data": {
                    "Cmd": cmd,
                    "Data": data or {},
                    "RequestID": str(uuid.uuid4()),
                    "MainboardID": self._mainboard_id,
                    "TimeStamp": int(time.time()),
                    "From": 0,
                },
                "Topic": f"sdcp/request/{self._mainboard_id}",
            }
        )

    async def _send(self, cmd: int, data: dict | None = None) -> None:
        ws = self._ws
        if ws is None:
            raise PrinterUnreachableError(f"{self.name}: not connected")
        async with self._send_lock:
            await ws.send(self._cmd(cmd, data))

    # -- live status stream -------------------------------------------------

    async def stream(self) -> AsyncIterator[PrinterStatus]:
        if not self._mainboard_id:
            self._mainboard_id = await self._discover()

        loop = asyncio.get_running_loop()
        url = f"ws://{self.host}:{_WS_PORT}/websocket"
        async with websockets.connect(url, open_timeout=8, ping_interval=None) as ws:
            self._ws = ws
            try:
                await self._send(_CMD_STATUS)
                # Enable the built-in MJPEG camera so go2rtc can pull it (best-effort).
                try:
                    await self._send(_CMD_ENABLE_VIDEO, {"Enable": 1})
                except Exception:
                    log.debug("%s: could not enable camera", self.printer_id)
                next_poll = loop.time() + self._poll
                while True:
                    wait = max(0.05, next_poll - loop.time())
                    try:
                        raw = await asyncio.wait_for(ws.recv(), timeout=wait)
                        msg = json.loads(raw)
                        if "Status" in msg:  # a status push (not an ack)
                            yield self._to_status(msg["Status"])
                    except asyncio.TimeoutError:
                        pass
                    # periodic status request doubles as keep-alive (idle ~60s).
                    if loop.time() >= next_poll:
                        await self._send(_CMD_STATUS)
                        next_poll = loop.time() + self._poll
            finally:
                self._ws = None

    def _to_status(self, st: dict) -> PrinterStatus:
        pi = st.get("PrintInfo", {})
        err = pi.get("ErrorNumber", 0)
        state = PrinterState.ERROR if err else _SDCP_STATE.get(pi.get("Status", 0), PrinterState.IDLE)
        active = state in (PrinterState.PRINTING, PrinterState.PAUSED)

        # Progress reported as a percentage (0-100); verify units on a real print.
        progress = (pi.get("Progress", 0) / 100.0) if active else None

        temps: dict[str, float] = {}
        if "TempOfNozzle" in st:
            temps["nozzle"] = round(st["TempOfNozzle"], 1)
        if "TempOfHotbed" in st:
            temps["bed"] = round(st["TempOfHotbed"], 1)
        if st.get("TempOfBox"):
            temps["chamber"] = round(st["TempOfBox"], 1)

        return PrinterStatus(
            printer_id=self.printer_id,
            name=self.name,
            state=state,
            capabilities=self.capabilities,
            progress=progress,
            eta_seconds=None,  # TODO: confirm CurrentTicks/TotalTicks units on a print
            current_job=(pi.get("Filename") or None) if active else None,
            current_layer=pi.get("CurrentLayer") if active else None,
            total_layers=pi.get("TotalLayer") if active else None,
            temps=temps,
            message=(f"error {err}" if err else None),
            camera_stream=self._camera,
        )

    # -- control (Cmd codes; confirm on a throwaway print) ------------------

    async def pause(self) -> None:
        self._require(Capability.PAUSE)
        await self._send(_CMD_PAUSE)

    async def resume(self) -> None:
        self._require(Capability.RESUME)
        await self._send(_CMD_RESUME)

    async def stop(self) -> None:
        self._require(Capability.STOP)
        await self._send(_CMD_STOP)
