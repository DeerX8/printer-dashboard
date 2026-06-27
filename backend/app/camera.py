"""Dynamic go2rtc stream registration for UI-attached cameras.

When a printer gets a camera_url from the Settings UI (e.g. a UniFi RTSP feed
for a printer with no built-in camera), we register it as a go2rtc stream named
after the printer id and point camera_stream at it. UniFi Protect URLs are
normalized to the rtspx:// scheme (and the ?enableSrtp suffix dropped), which is
what go2rtc needs.
"""
from __future__ import annotations

import logging
import os

import httpx

log = logging.getLogger(__name__)

# go2rtc API base. base_path is /go2rtc; override the host in Docker via env.
GO2RTC_API = os.getenv("GO2RTC_API", "http://127.0.0.1:1984/go2rtc/api")


def normalize_source(url: str) -> str:
    """UniFi Protect: rtsps://...?enableSrtp -> rtspx://... (no query)."""
    src = url.strip()
    if src.startswith("rtsps://"):
        src = "rtspx://" + src[len("rtsps://") :]
    if src.startswith("rtspx://"):
        src = src.split("?", 1)[0]
    return src


async def register_camera(name: str, source: str) -> None:
    """Add/replace a go2rtc stream. Raises on failure (caller maps to HTTP)."""
    src = normalize_source(source)
    async with httpx.AsyncClient(timeout=8.0) as client:
        resp = await client.put(f"{GO2RTC_API}/streams", params={"name": name, "src": src})
        resp.raise_for_status()
    log.info("registered go2rtc stream %s -> %s", name, src)


async def unregister_camera(name: str) -> None:
    """Remove a go2rtc stream. Best-effort (never raises)."""
    try:
        async with httpx.AsyncClient(timeout=8.0) as client:
            await client.delete(f"{GO2RTC_API}/streams", params={"src": name})
    except Exception:  # pragma: no cover - best-effort
        log.debug("could not unregister go2rtc stream %s", name)
