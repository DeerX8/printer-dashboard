// Thin client for the Settings CRUD API (/api/config/*).
const BASE = '/api/config'

async function req(path: string, opts?: RequestInit): Promise<any> {
  const res = await fetch(BASE + path, {
    headers: { 'Content-Type': 'application/json' },
    ...opts,
  })
  if (!res.ok) {
    const detail = await res.json().catch(() => ({}))
    throw new Error(detail?.detail ?? `Request failed (${res.status})`)
  }
  return res.status === 204 ? null : res.json()
}

export type AdapterField = {
  key: string
  label: string
  required?: boolean
  secret?: boolean
  type?: string
  default?: unknown
}
export type AdapterTypes = Record<string, { label: string; fields: AdapterField[] }>
export type PrinterConfig = Record<string, any>

export const configApi = {
  types: (): Promise<AdapterTypes> => req('/adapter-types'),
  list: (): Promise<PrinterConfig[]> => req('/printers'),
  add: (body: PrinterConfig) => req('/printers', { method: 'POST', body: JSON.stringify(body) }),
  update: (id: string, body: PrinterConfig) =>
    req(`/printers/${id}`, { method: 'PUT', body: JSON.stringify(body) }),
  remove: (id: string) => req(`/printers/${id}`, { method: 'DELETE' }),
}
