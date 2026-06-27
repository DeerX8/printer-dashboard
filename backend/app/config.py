"""Config loading + the type->adapter registry.

Printers are listed in ``config.yaml`` (gitignored). Each entry maps a ``type``
string to an adapter class via ``ADAPTER_TYPES``. Adding a brand later = write
the adapter file + add ONE line here. A malformed file or a single bad entry is
logged and skipped, never crashing startup. Secrets are referenced as
``${ENV_VAR}`` and resolved from the environment (never stored in the repo).
"""
from __future__ import annotations

import logging
import os
import re
from pathlib import Path
from typing import Any

import yaml

from app.adapters.base import PrinterAdapter
from app.adapters.bambu import BambuAdapter
from app.adapters.fake import FakeAdapter
from app.adapters.moonraker import MoonrakerAdapter
from app.adapters.sdcp import SdcpAdapter

log = logging.getLogger(__name__)

# The registry. Adding a brand = one import + one line here.
ADAPTER_TYPES: dict[str, type[PrinterAdapter]] = {
    "fake": FakeAdapter,
    "moonraker": MoonrakerAdapter,
    "sdcp": SdcpAdapter,
    "bambu": BambuAdapter,
}

# Per-type field descriptors driving the Settings UI add/edit form.
ADAPTER_TYPE_FIELDS: dict[str, dict] = {
    "moonraker": {
        "label": "Klipper / Moonraker",
        "fields": [
            {"key": "host", "label": "Host / IP", "required": True},
            {"key": "port", "label": "Port", "type": "number", "default": 7125},
        ],
    },
    "sdcp": {
        "label": "Elegoo Centauri (SDCP)",
        "fields": [{"key": "host", "label": "Host / IP", "required": True}],
    },
    "bambu": {
        "label": "Bambu Lab (MQTT)",
        "fields": [
            {"key": "host", "label": "Host / IP", "required": True},
            {"key": "serial", "label": "Serial", "required": True},
            {"key": "access_code", "label": "Access code", "required": True, "secret": True},
        ],
    },
    "fake": {"label": "Demo (simulated)", "fields": []},
}

_ENV_RE = re.compile(r"\$\{([A-Za-z_][A-Za-z0-9_]*)\}")


def _expand_env(value: Any) -> Any:
    """Recursively replace ${VAR} with os.environ values (warns on undefined)."""
    if isinstance(value, str):
        def repl(match: re.Match[str]) -> str:
            name = match.group(1)
            if name not in os.environ:
                log.warning("config references undefined env var ${%s}; using empty string", name)
            return os.environ.get(name, "")

        return _ENV_RE.sub(repl, value)
    if isinstance(value, dict):
        return {k: _expand_env(v) for k, v in value.items()}
    if isinstance(value, list):
        return [_expand_env(v) for v in value]
    return value


def _find_config(explicit: str | None = None) -> Path | None:
    """Locate config.yaml deterministically: explicit arg, then $FLEET_CONFIG,
    then the repo-root config.yaml, then the CWD. No open-ended parent walk (so
    an unrelated config.yaml elsewhere on disk can't be picked up)."""
    candidates: list[Path] = []
    if explicit:
        candidates.append(Path(explicit))
    env = os.getenv("FLEET_CONFIG")
    if env:
        candidates.append(Path(env))
    # backend/app/config.py -> repo root is two parents up.
    candidates.append(Path(__file__).resolve().parents[2] / "config.yaml")
    candidates.append(Path.cwd() / "config.yaml")
    for cand in candidates:
        if cand.exists():
            return cand
    return None


def load_printer_configs(explicit: str | None = None) -> list[dict]:
    """Return the list of printer config dicts (env-expanded), or [] on any
    problem (missing/unreadable/malformed file). Never raises."""
    path = _find_config(explicit)
    if path is None:
        log.warning("no config.yaml found; starting with an empty fleet")
        return []
    log.info("loading printers from %s", path)
    try:
        raw = yaml.safe_load(path.read_text())
    except (yaml.YAMLError, OSError) as exc:
        log.error("could not read/parse %s: %s; starting with an empty fleet", path, exc)
        return []
    if not isinstance(raw, dict):
        log.error("config %s is not a mapping; starting with an empty fleet", path)
        return []
    printers = raw.get("printers", [])
    if not isinstance(printers, list):
        log.error("config %s: 'printers' must be a list; ignoring", path)
        return []
    return [_expand_env(p) for p in printers]


def build_adapter(cfg: dict) -> PrinterAdapter | None:
    """Build one adapter from a config entry, or None if it can't be built.
    Guarded so a single bad entry can never abort fleet startup."""
    if not isinstance(cfg, dict):
        # A non-mapping entry (e.g. a bare string) carries no secrets, safe to log.
        log.warning("ignoring non-mapping printer entry: %r", cfg)
        return None
    ptype = cfg.get("type")
    cls = ADAPTER_TYPES.get(ptype)
    if cls is None:
        log.warning("unknown printer type %r for id %r; skipping", ptype, cfg.get("id"))
        return None
    if "id" not in cfg:
        # Do NOT log the whole entry — it may contain env-expanded secrets.
        log.warning("printer config of type %r is missing 'id'; skipping", ptype)
        return None
    kwargs = {k: v for k, v in cfg.items() if k != "type"}
    kwargs["printer_id"] = kwargs.pop("id")
    try:
        return cls(**kwargs)
    except Exception:
        log.exception("failed to build adapter for id %r; skipping", cfg.get("id"))
        return None
