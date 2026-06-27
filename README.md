# Printer Fleet Dashboard

A self-hosted web dashboard that gathers all your 3D printers in one place:
live status, live camera (from Step 2), and basic control (pause / resume / stop).
Every printer brand sits behind a common **adapter** interface, so the manager
and the frontend never know about a specific protocol — adding a brand is a new
file in `backend/app/adapters/`.

## Architecture

```
Browser ── REST + WebSocket ──> FastAPI backend ──> PrinterAdapter (per brand)
                                  │                   ├─ MoonrakerAdapter (Neptune 4 Max)
                                  │                   ├─ FakeAdapter (simulated)
                                  │                   └─ … (Centauri / Bambu / Anycubic — later)
                                  └─ SQLite (registry + audit log)
   go2rtc (camera, Step 2) ── WebRTC/MSE ──> Browser
```

- **`PrinterAdapter`** (`app/adapters/base.py`) — the one interface every brand
  implements. `stream()` yields a `PrinterStatus` on every change (push or poll —
  the manager doesn't care).
- **`PrinterManager`** (`app/manager.py`) — one supervised async task per printer.
  A failing adapter only marks *that* printer `offline` and retries; it never
  crashes the app. Broadcasts to the browser only when status actually changes.
- **`Hub`** (`app/hub.py`) — WebSocket fan-out with per-client queues, so one slow
  browser can't stall the others.
- **Frontend** (`frontend/`) — React + Vite. Cards driven entirely by
  `PrinterStatus` + `capabilities`, so controls disable themselves per printer.

## Stack

Python 3.12+ · FastAPI · SQLModel (SQLite) · httpx · websockets ·
React 18 · Vite · TypeScript. Camera: go2rtc. Deploy: Docker Compose + Caddy.

## Run (development)

The backend runs on a Debian LXC; the frontend dev server too. Source is edited
elsewhere and synced over with `scripts/sync.sh`.

```bash
# backend
cd backend
python3 -m venv .venv
.venv/bin/pip install -r requirements-dev.txt
.venv/bin/python -m uvicorn app.main:app --host 0.0.0.0 --port 8000

# frontend (another shell)
cd frontend
npm install
npm run dev -- --host 0.0.0.0 --port 5173
```

Then open `http://<host>:5173/`. The Vite dev server proxies `/api` and `/ws`
to the backend.

## Configuration

Copy the examples and fill in real values (the real files are gitignored):

```bash
cp config.example.yaml config.yaml     # printer list
cp .env.example .env                    # secrets referenced as ${VAR}
```

`config.yaml` lists printers; `type` selects the adapter:

```yaml
printers:
  - id: neptune4
    name: "Neptune 4 Max"
    type: moonraker
    host: 192.168.x.x
    port: 80            # stock Elegoo proxies Moonraker on :80; vanilla Klipper :7125
  - id: demo1
    name: "Demo Printer"
    type: fake          # simulated — needs no hardware
```

Secrets (e.g. a Bambu access code) go in `.env`, never in the repo.

## Tests

```bash
cd backend && .venv/bin/python -m pytest
```

## Build order / status

1. ✅ Skeleton + MoonrakerAdapter (Neptune 4 Max) + live dashboard
2. ⬜ go2rtc camera streams
3. ⬜ Centauri Carbon ×2 (SDCP)
4. ⬜ Bambu P2S (MQTT) + RTSPS camera
5. ⬜ Anycubic Kobra 3 (LAN MQTT, camera-only fallback)
6. ⬜ Docker Compose + Caddy, deploy to the LXC

## Project agents

`.claude/agents/` holds focused subagents (`planner`, `coder`, `tester`) used to
drive each feature through plan → code → test on real hardware.
