"""PrinterAdapter port (Protocol) + shared BaseAdapter plumbing.

The manager depends ONLY on the ``PrinterAdapter`` Protocol below -- never on a
concrete adapter class. That is what lets new brands (Bambu, SDCP/Centauri,
Anycubic) be added without ever editing the manager or the frontend.

Event-driven vs polled is an implementation detail of each adapter's
``stream()``:
  * push brands (Moonraker WS, Bambu MQTT, SDCP WS) yield on each event;
  * polled / camera-only brands loop ``yield await poll(); await sleep(n)``.
The manager just does ``async for status in adapter.stream()`` and stays
agnostic.
"""
from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from typing import Protocol, runtime_checkable

import httpx

from app.models import Capability, PrinterState, PrinterStatus

log = logging.getLogger(__name__)


class CapabilityError(RuntimeError):
    """A control method was called for a capability the printer lacks.

    The router translates this to HTTP 422.
    """


class StateConflictError(RuntimeError):
    """A control method is valid but illegal in the current state
    (e.g. pause while idle). The router translates this to HTTP 409.
    """


class AdapterError(RuntimeError):
    """An adapter failed talking to the printer (bad/unexpected response).
    The router translates this to HTTP 502.
    """


class PrinterUnreachableError(AdapterError):
    """The printer could not be reached (connect/timeout/network).
    The router translates this to HTTP 503.
    """


@runtime_checkable
class PrinterAdapter(Protocol):
    """The single port every brand implements.

    Structural typing: a class satisfies this just by having these members --
    no inheritance required. ``@runtime_checkable`` only verifies member *names*
    exist (a shallow check used at plugin-load); rely on a type checker for the
    real structural guarantee.
    """

    #: Stable id, matches the ``id`` in config.yaml and the registry/DB.
    printer_id: str
    #: Human-friendly name shown on the card.
    name: str
    #: What this printer can be told to do. Camera-only => ``frozenset()``.
    capabilities: frozenset[Capability]

    def stream(self) -> AsyncIterator[PrinterStatus]:
        """Yield a fresh ``PrinterStatus`` whenever the printer state changes.

        Push adapters yield on each incoming event; polled adapters yield on each
        tick. MUST run until cancelled. MAY raise on connection loss -- the
        manager's supervisor catches it, marks the printer OFFLINE, and restarts
        the stream with backoff. Implementations SHOULD yield an OFFLINE status
        themselves when they detect a disconnect, if they can.
        """
        ...

    async def pause(self) -> None:
        """Pause the active print. Raise CapabilityError/StateConflictError as
        appropriate; callers check ``capabilities`` first."""
        ...

    async def resume(self) -> None:
        """Resume a paused print."""
        ...

    async def stop(self) -> None:
        """Cancel the active print (non-resumable)."""
        ...

    async def aclose(self) -> None:
        """Release resources (HTTP/WS/MQTT clients). Called on shutdown."""
        ...


class BaseAdapter:
    """Concrete shared plumbing for all brand adapters.

    NOTE: deliberately does NOT inherit ``PrinterAdapter`` (the Protocol). Brand
    adapters subclass ``BaseAdapter`` and *structurally* satisfy the Protocol.
    Provides a pooled httpx client, capability guarding, and a canonical OFFLINE
    status. Brand adapters override ``stream()`` and (where supported) the
    control methods.
    """

    #: Brands override this as a class or instance attribute.
    capabilities: frozenset[Capability] = frozenset()

    def __init__(self, printer_id: str, name: str, **_: object) -> None:
        self.printer_id = printer_id
        self.name = name
        self._client: httpx.AsyncClient | None = None
        # go2rtc stream name; subclasses set this from their camera_stream config.
        self._camera: str | None = None

    # -- shared helpers -----------------------------------------------------

    @property
    def http(self) -> httpx.AsyncClient:
        """Lazily-created, connection-pooled async HTTP client (reused)."""
        if self._client is None:
            self._client = httpx.AsyncClient(timeout=10.0)
        return self._client

    def _require(self, cap: Capability) -> None:
        if cap not in self.capabilities:
            raise CapabilityError(
                f"{self.name} ({self.printer_id}) lacks capability '{cap.value}'"
            )

    def offline_status(self, message: str | None = None) -> PrinterStatus:
        """Canonical OFFLINE status, used by adapters and the supervisor.

        Keeps ``camera_stream`` so an independent (e.g. UniFi) feed still shows
        even when the printer's control connection is down.
        """
        return PrinterStatus(
            printer_id=self.printer_id,
            name=self.name,
            state=PrinterState.OFFLINE,
            capabilities=self.capabilities,
            message=message,
            camera_stream=self._camera,
        )

    # -- default control: camera-only adapters can keep these as-is ---------

    async def pause(self) -> None:
        self._require(Capability.PAUSE)

    async def resume(self) -> None:
        self._require(Capability.RESUME)

    async def stop(self) -> None:
        self._require(Capability.STOP)

    async def aclose(self) -> None:
        if self._client is not None:
            await self._client.aclose()
            self._client = None

    # Subclasses MUST implement stream().
    def stream(self) -> AsyncIterator[PrinterStatus]:  # pragma: no cover
        raise NotImplementedError
