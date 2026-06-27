"""Cross-brand status model + state/capability enums + SQLModel tables.

``PrinterStatus`` is the ONE shape the manager stores, the WebSocket broadcasts,
and the React card renders. It is designed so all four printer brands fit
without later edits: every field some brand lacks (progress, eta, temps,
current_job, camera_stream) is optional. ``capabilities`` travels WITH the
status so the frontend can enable/disable buttons per-printer (a camera-only
printer simply has no capabilities -> no buttons).
"""
from __future__ import annotations

from datetime import datetime, timezone
from enum import Enum

from pydantic import BaseModel, Field as PydField
from sqlmodel import Field, SQLModel


def utcnow() -> datetime:
    """Timezone-aware UTC now (used as a default factory)."""
    return datetime.now(timezone.utc)


# ---------------------------------------------------------------------------
# Enums
# ---------------------------------------------------------------------------
class PrinterState(str, Enum):
    """Normalized cross-brand state. Each adapter maps its native states here.

    Subclasses ``str`` so it serializes cleanly over JSON/WS and into SQLite.
    """

    IDLE = "idle"          # connected, no active job (Moonraker "standby"/"complete")
    PRINTING = "printing"
    PAUSED = "paused"
    ERROR = "error"        # printer reachable but in an error/shutdown state
    OFFLINE = "offline"    # adapter cannot reach the printer at all


class Capability(str, Enum):
    """What an adapter supports. Control endpoints gate on these.

    A camera-only printer (e.g. an Anycubic with no local control) reports an
    empty capability set, so every control button is disabled and every control
    call is rejected with HTTP 422.
    """

    PAUSE = "pause"
    RESUME = "resume"
    STOP = "stop"
    CAMERA = "camera"


# ---------------------------------------------------------------------------
# Live status (in-memory + WS payload) -- NOT a DB table
# ---------------------------------------------------------------------------
class PrinterStatus(BaseModel):
    """A single normalized snapshot of one printer.

    Equality (via :meth:`changed_from`) drives push-on-change in the manager,
    so only fields that constitute a *meaningful* change are compared
    (``updated_at`` is excluded and temperatures are rounded to whole degrees
    to avoid flooding the WebSocket with sub-degree jitter).
    """

    printer_id: str
    name: str
    state: PrinterState
    capabilities: frozenset[Capability] = frozenset()

    # All optional: a brand that lacks a field simply omits it.
    progress: float | None = None          # 0.0-1.0, None if unknown
    eta_seconds: int | None = None         # remaining time; None if not derivable
    current_job: str | None = None         # filename / subtask name
    current_layer: int | None = None
    total_layers: int | None = None
    temps: dict[str, float] = PydField(default_factory=dict)  # {"nozzle": 210.0, "bed": 60.0}
    message: str | None = None             # error text / status note

    # Present from Step 1 (always None for now); Step 2 (go2rtc) will populate it.
    # Adding camera support later requires NO model or frontend change.
    camera_stream: str | None = None       # go2rtc stream name (or URL)

    updated_at: datetime = PydField(default_factory=utcnow)

    def changed_from(self, other: "PrinterStatus | None") -> bool:
        """True if this status is a meaningful change versus ``other``.

        Excludes ``updated_at`` (always moves) and rounds temperatures so a
        0.1 C wobble does not count as a change.
        """
        if other is None:
            return True
        a = self.model_dump(exclude={"updated_at"})
        b = other.model_dump(exclude={"updated_at"})
        a["temps"] = {k: round(v) for k, v in self.temps.items()}
        b["temps"] = {k: round(v) for k, v in other.temps.items()}
        return a != b


# ---------------------------------------------------------------------------
# Durable tables (SQLite via SQLModel) -- registry + append-only audit log
# ---------------------------------------------------------------------------
class Printer(SQLModel, table=True):
    """Registry row mirroring a ``config.yaml`` entry. Brand-specific connection
    detail lives in ``config_json`` so the schema need not know every brand.
    """

    id: str = Field(primary_key=True)      # matches PrinterStatus.printer_id
    name: str
    type: str                              # registry key: "moonraker", ...
    config_json: str = "{}"                # opaque per-brand config (host, etc.)
    enabled: bool = True
    created_at: datetime = Field(default_factory=utcnow)


class PrinterEvent(SQLModel, table=True):
    """Append-only audit log: one row per control action / state transition.

    INSERT only -- never UPDATE/DELETE.
    """

    id: int | None = Field(default=None, primary_key=True)
    printer_id: str = Field(foreign_key="printer.id", index=True)
    event_type: str                        # "pause", "stop", "state_change", ...
    payload: str = "{}"                    # JSON detail
    created_at: datetime = Field(default_factory=utcnow, index=True)
