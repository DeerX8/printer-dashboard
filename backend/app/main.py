"""FastAPI application: lifespan wiring + REST routers + the /ws live feed.

``lifespan`` is the single ownership point: it creates the DB, builds the
PrinterManager from config.yaml, starts one task per printer, and tears
everything down on shutdown. Nothing spawns tasks at import time.
"""
from __future__ import annotations

import asyncio
import logging
from contextlib import asynccontextmanager

from fastapi import FastAPI, WebSocket, WebSocketDisconnect

from app import registry
from app.camera import register_camera
from app.config import build_adapter, load_printer_configs
from app.db import init_db
from app.hub import Hub
from app.manager import PrinterManager
from app.routers import config as config_router
from app.routers import printers as printers_router

logging.basicConfig(
    level=logging.INFO,
    format="%(asctime)s %(levelname)-7s %(name)s: %(message)s",
)
log = logging.getLogger("fleet")


@asynccontextmanager
async def lifespan(app: FastAPI):
    await init_db()
    hub = Hub()
    manager = PrinterManager(hub)

    # config.yaml seeds the DB registry on first run; the DB is then the source
    # of truth the Settings UI manages.
    await registry.seed_from_config(load_printer_configs())
    for cfg in await registry.list_registry():
        # Re-register any UI-attached camera so dynamic go2rtc streams survive a
        # restart (built-in cameras live in go2rtc.yaml and need no re-add).
        if cfg.get("camera_url"):
            try:
                await register_camera(cfg["id"], cfg["camera_url"])
            except Exception:
                log.warning("could not re-register camera for %s", cfg.get("id"))
        adapter = build_adapter(cfg)
        if adapter is not None:
            manager.add_adapter(adapter, ptype=cfg.get("type", ""))
            log.info("registered printer %s (%s)", adapter.printer_id, cfg.get("type"))
    manager.start()

    app.state.hub = hub
    app.state.manager = manager
    log.info("fleet started with %d printer(s)", len(manager.list_statuses()))
    try:
        yield
    finally:
        await manager.shutdown()
        log.info("fleet stopped")


app = FastAPI(title="Printer Fleet Dashboard", version="0.1.0", lifespan=lifespan)
app.include_router(printers_router.router)
app.include_router(config_router.router)


@app.get("/api/health")
def health() -> dict:
    return {"status": "ok"}


async def _ws_writer(websocket: WebSocket, queue: asyncio.Queue) -> None:
    while True:
        message = await queue.get()
        await websocket.send_json(message)


async def _ws_reader(websocket: WebSocket) -> None:
    """Drain the receive channel so a client disconnect is noticed promptly
    (even during idle periods with no broadcasts to fail on)."""
    while True:
        message = await websocket.receive()
        if message["type"] == "websocket.disconnect":
            return


@app.websocket("/ws")
async def ws_endpoint(websocket: WebSocket) -> None:
    hub: Hub = websocket.app.state.hub
    manager: PrinterManager = websocket.app.state.manager
    queue = await hub.register(websocket)
    try:
        # Full snapshot on connect (authoritative — lets the client drop printers
        # that no longer exist), then incremental {"type":"update"} frames.
        await websocket.send_json({"type": "snapshot", "printers": manager.snapshot()})

        writer = asyncio.create_task(_ws_writer(websocket, queue))
        reader = asyncio.create_task(_ws_reader(websocket))
        done, pending = await asyncio.wait(
            {writer, reader}, return_when=asyncio.FIRST_COMPLETED
        )
        for task in pending:
            task.cancel()
        # Retrieve results/exceptions so nothing is logged as "never retrieved".
        await asyncio.gather(*done, *pending, return_exceptions=True)
    except WebSocketDisconnect:
        pass
    finally:
        hub.unregister(websocket)
