"""Printer registry persisted in the DB ``printer`` table.

The DB is the source of truth the Settings UI manages. ``config.yaml`` only
*seeds* it on first run (entries whose id is not already in the DB). A printer's
brand-specific config (host, port, serial, access_code, camera_stream, ...) is
stored as JSON in ``Printer.config_json``; ``id``/``name``/``type`` are columns.

A "config dict" here is the flat shape adapters expect:
``{"id", "name", "type", ...brand fields...}``.
"""
from __future__ import annotations

import json

from sqlalchemy import select

from app.db import async_session
from app.models import Printer

_META_KEYS = ("id", "name", "type")


def _to_config(row: Printer) -> dict:
    extra = json.loads(row.config_json or "{}")
    return {"id": row.id, "name": row.name, "type": row.type, **extra}


def _split(config: dict) -> tuple[str, str, str, str]:
    extra = {k: v for k, v in config.items() if k not in _META_KEYS}
    return config["id"], config["name"], config["type"], json.dumps(extra)


async def seed_from_config(configs: list[dict]) -> None:
    """Insert config.yaml entries that are not already in the DB."""
    async with async_session() as session:
        for cfg in configs:
            pid = cfg.get("id")
            if not pid or not cfg.get("type"):
                continue
            if await session.get(Printer, pid) is None:
                _id, name, typ, cj = _split({"name": pid, **cfg})
                session.add(Printer(id=_id, name=name, type=typ, config_json=cj))
        await session.commit()


async def list_registry() -> list[dict]:
    async with async_session() as session:
        rows = (await session.execute(select(Printer))).scalars().all()
        return [_to_config(r) for r in rows if r.enabled]


async def get_registry(printer_id: str) -> dict | None:
    async with async_session() as session:
        row = await session.get(Printer, printer_id)
        return _to_config(row) if row is not None else None


async def upsert_registry(config: dict) -> None:
    _id, name, typ, cj = _split(config)
    async with async_session() as session:
        row = await session.get(Printer, _id)
        if row is None:
            session.add(Printer(id=_id, name=name, type=typ, config_json=cj))
        else:
            row.name = name
            row.type = typ
            row.config_json = cj
        await session.commit()


async def delete_registry(printer_id: str) -> bool:
    async with async_session() as session:
        row = await session.get(Printer, printer_id)
        if row is None:
            return False
        await session.delete(row)
        await session.commit()
        return True
