import { useCallback, useEffect, useRef, useState } from 'react'
import type { ControlAction, PrinterStatus, WsMessage } from './types'

// Opens the /ws feed, keeps a map of printers keyed by id, applies the
// authoritative snapshot (replace) and live updates (merge), and reconnects
// automatically. Control actions POST to the REST API; the resulting state
// change comes back over the WebSocket.
export function useFleet() {
  const [printers, setPrinters] = useState<Record<string, PrinterStatus>>({})
  const [connected, setConnected] = useState(false)
  const wsRef = useRef<WebSocket | null>(null)
  const retryRef = useRef<number | null>(null)

  useEffect(() => {
    let closed = false

    function connect() {
      const proto = location.protocol === 'https:' ? 'wss' : 'ws'
      const ws = new WebSocket(`${proto}://${location.host}/ws`)
      wsRef.current = ws

      ws.onopen = () => setConnected(true)
      ws.onmessage = (event) => {
        const msg = JSON.parse(event.data) as WsMessage
        if (msg.type === 'snapshot') {
          // Authoritative: rebuild the map so printers the backend no longer
          // reports (removed/renamed) disappear instead of lingering.
          setPrinters(Object.fromEntries(msg.printers.map((p) => [p.printer_id, p])))
        } else if (msg.type === 'update') {
          setPrinters((prev) => ({ ...prev, [msg.printer.printer_id]: msg.printer }))
        } else if (msg.type === 'remove') {
          setPrinters((prev) => {
            const next = { ...prev }
            delete next[msg.printer_id]
            return next
          })
        }
      }
      ws.onclose = () => {
        setConnected(false)
        if (!closed) {
          if (retryRef.current) window.clearTimeout(retryRef.current)
          retryRef.current = window.setTimeout(connect, 1500)
        }
      }
      ws.onerror = () => ws.close()
    }

    connect()
    return () => {
      closed = true
      if (retryRef.current) window.clearTimeout(retryRef.current)
      wsRef.current?.close()
    }
  }, [])

  const control = useCallback(async (id: string, action: ControlAction) => {
    const res = await fetch(`/api/printers/${id}/${action}`, { method: 'POST' })
    if (!res.ok) {
      const detail = await res.json().catch(() => ({}))
      throw new Error(detail?.detail ?? `${action} failed (${res.status})`)
    }
  }, [])

  return { printers, connected, control }
}
