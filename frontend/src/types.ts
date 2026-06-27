export type PrinterState = 'idle' | 'printing' | 'paused' | 'error' | 'offline'
export type Capability = 'pause' | 'resume' | 'stop' | 'camera'
export type ControlAction = 'pause' | 'resume' | 'stop'

// Mirror of backend app/models.py PrinterStatus (model_dump(mode="json")).
export interface PrinterStatus {
  printer_id: string
  name: string
  state: PrinterState
  capabilities: Capability[]
  progress: number | null
  eta_seconds: number | null
  current_job: string | null
  current_layer: number | null
  total_layers: number | null
  temps: Record<string, number>
  message: string | null
  camera_stream: string | null
  updated_at: string
}

// Frames sent over /ws: one authoritative snapshot on connect, then deltas.
export type WsMessage =
  | { type: 'snapshot'; printers: PrinterStatus[] }
  | { type: 'update'; printer: PrinterStatus }
  | { type: 'remove'; printer_id: string }
