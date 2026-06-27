"""REST endpoints for listing printers and issuing control actions.

Reads come from the manager's in-memory store (fast, no DB). Control actions are
delegated to the manager, which maps adapter errors to HTTP status codes:
  * unknown printer        -> 404
  * capability unsupported -> 422 (CapabilityError)
  * illegal in this state  -> 409 (StateConflictError)
  * printer unreachable    -> 503 (PrinterUnreachableError)
  * other adapter failure  -> 502 (AdapterError)
"""
from __future__ import annotations

from fastapi import APIRouter, HTTPException, Request

from app.adapters.base import (
    AdapterError,
    CapabilityError,
    PrinterUnreachableError,
    StateConflictError,
)
from app.manager import PrinterManager

router = APIRouter(prefix="/api", tags=["printers"])


def _manager(request: Request) -> PrinterManager:
    return request.app.state.manager


@router.get("/printers")
def list_printers(request: Request) -> list[dict]:
    return _manager(request).snapshot()


@router.get("/printers/{printer_id}")
def get_printer(request: Request, printer_id: str) -> dict:
    status = _manager(request).get_status(printer_id)
    if status is None:
        raise HTTPException(status_code=404, detail=f"unknown printer '{printer_id}'")
    return status.model_dump(mode="json")


async def _control(request: Request, printer_id: str, action: str) -> dict:
    manager = _manager(request)
    try:
        await manager.control(printer_id, action)
    except KeyError:
        raise HTTPException(status_code=404, detail=f"unknown printer '{printer_id}'")
    except CapabilityError as exc:
        raise HTTPException(status_code=422, detail=str(exc))
    except StateConflictError as exc:
        raise HTTPException(status_code=409, detail=str(exc))
    except PrinterUnreachableError as exc:
        raise HTTPException(status_code=503, detail=str(exc))
    except AdapterError as exc:
        raise HTTPException(status_code=502, detail=str(exc))
    return {"ok": True, "printer_id": printer_id, "action": action}


@router.post("/printers/{printer_id}/pause")
async def pause(request: Request, printer_id: str) -> dict:
    return await _control(request, printer_id, "pause")


@router.post("/printers/{printer_id}/resume")
async def resume(request: Request, printer_id: str) -> dict:
    return await _control(request, printer_id, "resume")


@router.post("/printers/{printer_id}/stop")
async def stop(request: Request, printer_id: str) -> dict:
    return await _control(request, printer_id, "stop")
