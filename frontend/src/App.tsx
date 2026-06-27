import { useState } from 'react'
import { PrinterCard } from './PrinterCard'
import { Settings } from './Settings'
import { useFleet } from './useFleet'
import type { PrinterState } from './types'

const SUMMARY: { label: string; states: PrinterState[]; tone: string }[] = [
  { label: 'printing', states: ['printing'], tone: 'printing' },
  { label: 'paused', states: ['paused'], tone: 'paused' },
  { label: 'attention', states: ['error', 'offline'], tone: 'offline' },
]

function LayersMark() {
  return (
    <svg className="brand__logo" viewBox="0 0 24 24" width="26" height="26" aria-hidden>
      <rect x="3" y="16" width="18" height="3" rx="1.5" />
      <rect x="5" y="11.5" width="14" height="3" rx="1.5" />
      <rect x="7" y="7" width="10" height="3" rx="1.5" />
      <rect className="brand__logo-top" x="9" y="2.5" width="6" height="3" rx="1.5" />
    </svg>
  )
}

export default function App() {
  const { printers, connected, control } = useFleet()
  const [showSettings, setShowSettings] = useState(false)
  const list = Object.values(printers).sort((a, b) => a.printer_id.localeCompare(b.printer_id))
  const count = (states: PrinterState[]) => list.filter((p) => states.includes(p.state)).length

  return (
    <div className="app">
      <header className="topbar">
        <div className="brand">
          <LayersMark />
          <div>
            <h1 className="brand__name">Printer Fleet</h1>
            <p className="brand__sub">
              {list.length} machine{list.length === 1 ? '' : 's'} · live telemetry
            </p>
          </div>
        </div>

        <div className="summary">
          {SUMMARY.map((s) => (
            <div className="stat" data-tone={s.tone} key={s.label}>
              <span className="stat__value">{count(s.states)}</span>
              <span className="stat__label">{s.label}</span>
            </div>
          ))}
          <span
            className={`live ${connected ? 'live--up' : 'live--down'}`}
            role="status"
            aria-live="polite"
          >
            <span className="live__dot" aria-hidden />
            {connected ? 'Live' : 'Reconnecting'}
          </span>
          <button
            className="gear"
            onClick={() => setShowSettings(true)}
            aria-label="Settings"
            title="Settings"
          >
            <svg
              viewBox="0 0 24 24"
              width="18"
              height="18"
              fill="none"
              stroke="currentColor"
              strokeWidth="1.8"
              strokeLinecap="round"
              strokeLinejoin="round"
              aria-hidden
            >
              <circle cx="12" cy="12" r="3" />
              <path d="M19.4 15a1.65 1.65 0 00.33 1.82l.06.06a2 2 0 11-2.83 2.83l-.06-.06a1.65 1.65 0 00-1.82-.33 1.65 1.65 0 00-1 1.51V21a2 2 0 01-4 0v-.09A1.65 1.65 0 009 19.4a1.65 1.65 0 00-1.82.33l-.06.06a2 2 0 11-2.83-2.83l.06-.06a1.65 1.65 0 00.33-1.82 1.65 1.65 0 00-1.51-1H3a2 2 0 010-4h.09A1.65 1.65 0 004.6 9a1.65 1.65 0 00-.33-1.82l-.06-.06a2 2 0 112.83-2.83l.06.06a1.65 1.65 0 001.82.33H9a1.65 1.65 0 001-1.51V3a2 2 0 014 0v.09a1.65 1.65 0 001 1.51 1.65 1.65 0 001.82-.33l.06-.06a2 2 0 112.83 2.83l-.06.06a1.65 1.65 0 00-.33 1.82V9a1.65 1.65 0 001.51 1H21a2 2 0 010 4h-.09a1.65 1.65 0 00-1.51 1z" />
            </svg>
          </button>
        </div>
      </header>

      {showSettings && <Settings onClose={() => setShowSettings(false)} />}

      {list.length === 0 ? (
        <div className="empty">
          <p className="empty__title">No printers yet</p>
          <p className="empty__body">Add a printer to config.yaml and restart the backend.</p>
        </div>
      ) : (
        <main className="grid">
          {list.map((p) => (
            <PrinterCard key={p.printer_id} status={p} onControl={control} />
          ))}
        </main>
      )}

      <footer className="foot">Printer Fleet · v0.1 · Step 1</footer>
    </div>
  )
}
