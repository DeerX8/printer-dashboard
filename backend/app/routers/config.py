"""Settings API: CRUD over the printer registry, applied to the live fleet.

Adding/updating/removing a printer here persists to the DB registry AND takes
effect immediately via the PrinterManager's runtime CRUD (no restart). Secrets
are redacted in listings; a UI-supplied camera_url is registered with go2rtc.
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app import registry
from app.camera import register_camera, unregister_camera
from app.config import ADAPTER_TYPE_FIELDS, ADAPTER_TYPES, build_adapter
from app.manager import PrinterManager

router = APIRouter(prefix="/api/config", tags=["config"])

SECRET_KEYS = {"access_code", "api_key", "password"}


def _manager(request: Request) -> PrinterManager:
    return request.app.state.manager


def _redact(cfg: dict) -> dict:
    return {k: ("***" if k in SECRET_KEYS and v else v) for k, v in cfg.items()}


def _validate(cfg: dict) -> None:
    if not cfg.get("id") or not cfg.get("name") or not cfg.get("type"):
        raise HTTPException(status_code=422, detail="id, name and type are required")
    if cfg["type"] not in ADAPTER_TYPES:
        raise HTTPException(status_code=422, detail=f"unknown printer type '{cfg['type']}'")


async def _prepare(body: dict, *, existing: dict | None = None) -> dict:
    """Build a clean config dict from the request body: start from the existing
    config (on edit) so untouched fields persist, keep existing secrets when the
    form sent a redacted/empty value, and register a UI-supplied camera with
    go2rtc (persisting camera_url so it survives a go2rtc restart)."""
    cfg = dict(existing or {})
    cfg.update({k: v for k, v in body.items() if k != "camera_url"})
    if existing:
        for key in SECRET_KEYS:
            if cfg.get(key) in (None, "", "***") and existing.get(key):
                cfg[key] = existing[key]

    camera_url = (body.get("camera_url") or "").strip()
    if camera_url:
        try:
            await register_camera(cfg["id"], camera_url)
        except Exception as exc:
            raise HTTPException(status_code=502, detail=f"camera registration failed: {exc}")
        cfg["camera_stream"] = cfg["id"]
        cfg["camera_url"] = camera_url  # persisted so we can re-register on restart
    return cfg


@router.get("/adapter-types")
def adapter_types() -> dict:
    return ADAPTER_TYPE_FIELDS


@router.get("/printers")
async def list_printers() -> list[dict]:
    return [_redact(cfg) for cfg in await registry.list_registry()]


@router.post("/printers")
async def add_printer(request: Request, body: dict) -> dict:
    manager = _manager(request)
    cfg = await _prepare(body)
    _validate(cfg)
    if manager.has_printer(cfg["id"]) or await registry.get_registry(cfg["id"]):
        raise HTTPException(status_code=409, detail=f"printer '{cfg['id']}' already exists")
    adapter = build_adapter(cfg)
    if adapter is None:
        raise HTTPException(status_code=422, detail="could not build adapter from this config")
    await registry.upsert_registry(cfg)
    await manager.add_printer(adapter, ptype=cfg["type"])
    return {"ok": True, "id": cfg["id"]}


@router.put("/printers/{printer_id}")
async def update_printer(request: Request, printer_id: str, body: dict) -> dict:
    manager = _manager(request)
    existing = await registry.get_registry(printer_id)
    if existing is None:
        raise HTTPException(status_code=404, detail=f"unknown printer '{printer_id}'")
    cfg = await _prepare({**body, "id": printer_id}, existing=existing)
    _validate(cfg)
    adapter = build_adapter(cfg)
    if adapter is None:
        raise HTTPException(status_code=422, detail="could not build adapter from this config")
    await registry.upsert_registry(cfg)
    await manager.remove_printer(printer_id)
    await manager.add_printer(adapter, ptype=cfg["type"])
    return {"ok": True, "id": printer_id}


@router.delete("/printers/{printer_id}")
async def delete_printer(request: Request, printer_id: str) -> dict:
    manager = _manager(request)
    existed = await registry.delete_registry(printer_id)
    had_live = manager.has_printer(printer_id)
    await manager.remove_printer(printer_id)
    await unregister_camera(printer_id)
    if not existed and not had_live:
        raise HTTPException(status_code=404, detail=f"unknown printer '{printer_id}'")
    return {"ok": True, "id": printer_id}
