import { useEffect, useState } from 'react'
import { CameraView } from './CameraView'
import type { ControlAction, PrinterStatus } from './types'

const STATE_LABEL: Record<PrinterStatus['state'], string> = {
  idle: 'Idle',
  printing: 'Printing',
  paused: 'Paused',
  error: 'Error',
  offline: 'Offline',
}

function formatEta(seconds: number | null): string {
  if (seconds == null) return '—'
  const h = Math.floor(seconds / 3600)
  const m = Math.floor((seconds % 3600) / 60)
  if (h > 0) return `${h}h ${m.toString().padStart(2, '0')}m`
  if (m > 0) return `${m}m`
  return `${seconds}s`
}

const temp = (v: number | undefined) => (v == null ? '—' : `${Math.round(v)}°`)

function layers(current: number | null, total: number | null): string {
  if (current == null && total == null) return '—'
  return `${current ?? '—'}/${total ?? '—'}`
}

export function PrinterCard({
  status,
  onControl,
}: {
  status: PrinterStatus
  onControl: (id: string, action: ControlAction) => Promise<void>
}) {
  const [pending, setPending] = useState<ControlAction | null>(null)
  const [confirmingStop, setConfirmingStop] = useState(false)
  const [error, setError] = useState<string | null>(null)

  const caps = new Set(status.capabilities)
  const active = status.state === 'printing' || status.state === 'paused'
  const isPaused = status.state === 'paused'
  const pct = status.progress != null ? Math.round(status.progress * 100) : null

  const pauseResume: ControlAction = isPaused ? 'resume' : 'pause'
  const canPauseResume = active && caps.has(pauseResume) && pending == null
  const canStop = active && caps.has('stop') && pending == null

  // If the printer leaves the active set (finished / offline) mid-confirm,
  // collapse the stop dialog so a stale Confirm can't fire on an idle printer.
  useEffect(() => {
    if (!active) setConfirmingStop(false)
  }, [active])

  async function run(action: ControlAction) {
    setPending(action)
    setError(null)
    try {
      await onControl(status.printer_id, action)
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Action failed')
    } finally {
      setPending(null)
      setConfirmingStop(false)
    }
  }

  return (
    <article className="card" data-state={status.state}>
      <header className="card__head">
        <div className="card__id">
          <h2 className="card__name">{status.name}</h2>
          <span className="card__job">{status.current_job ?? 'No active job'}</span>
        </div>
        <span className="badge">
          <span className="badge__dot" aria-hidden />
          {STATE_LABEL[status.state]}
        </span>
      </header>

      <div className="cam" data-active={!status.camera_stream && status.state === 'printing'}>
        {status.camera_stream ? (
          <CameraView stream={status.camera_stream} />
        ) : (
          <span className="cam__placeholder">
            <svg viewBox="0 0 24 24" width="22" height="22" aria-hidden>
              <path
                fill="none"
                stroke="currentColor"
                strokeWidth="1.6"
                strokeLinejoin="round"
                d="M3 7.5h11.5v9H3zM14.5 11l5.5-3v8l-5.5-3z"
              />
            </svg>
            No camera feed
          </span>
        )}
      </div>

      <div className="prog">
        <div
          className="bar"
          role="progressbar"
          aria-label="Print progress"
          aria-valuenow={pct ?? undefined}
          aria-valuemin={0}
          aria-valuemax={100}
        >
          <span className="bar__fill" style={{ width: `${pct ?? 0}%` }} />
          {pct != null && pct > 0 && pct < 100 && (
            <span className="bar__edge" style={{ left: `${pct}%` }} aria-hidden />
          )}
        </div>
        <span className="prog__pct">{pct != null ? `${pct}%` : '—'}</span>
      </div>

      <dl className="telemetry">
        <div className="tel">
          <dt>Nozzle</dt>
          <dd>{temp(status.temps?.nozzle)}</dd>
        </div>
        <div className="tel">
          <dt>Bed</dt>
          <dd>{temp(status.temps?.bed)}</dd>
        </div>
        <div className="tel">
          <dt>ETA</dt>
          <dd>{formatEta(status.eta_seconds)}</dd>
        </div>
        <div className="tel">
          <dt>Layer</dt>
          <dd>{layers(status.current_layer, status.total_layers)}</dd>
        </div>
      </dl>

      {error && (
        <p className="card__error" role="alert">
          {error}
        </p>
      )}

      <div className="controls">
        <button
          className="btn"
          onClick={() => run(pauseResume)}
          disabled={!canPauseResume}
        >
          {pending === pauseResume ? '…' : isPaused ? 'Resume' : 'Pause'}
        </button>

        {confirmingStop && active ? (
          <div className="confirm" role="group" aria-label="Confirm stop">
            <span className="confirm__q">Stop print?</span>
            <button
              className="btn btn--danger"
              onClick={() => run('stop')}
              disabled={!canStop}
            >
              {pending === 'stop' ? '…' : 'Confirm'}
            </button>
            <button
              className="btn btn--ghost"
              onClick={() => setConfirmingStop(false)}
              disabled={pending != null}
            >
              Cancel
            </button>
          </div>
        ) : (
          <button
            className="btn btn--danger"
            onClick={() => setConfirmingStop(true)}
            disabled={!canStop}
          >
            Stop
          </button>
        )}
      </div>
    </article>
  )
}
