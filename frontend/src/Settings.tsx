import { useEffect, useState } from 'react'
import { configApi, type AdapterTypes, type PrinterConfig } from './configApi'

const SECRET_KEYS = ['access_code', 'api_key', 'password']

export function Settings({ onClose }: { onClose: () => void }) {
  const [printers, setPrinters] = useState<PrinterConfig[]>([])
  const [types, setTypes] = useState<AdapterTypes>({})
  const [form, setForm] = useState<PrinterConfig | null>(null)
  const [isNew, setIsNew] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [busy, setBusy] = useState(false)

  async function refresh() {
    try {
      setPrinters(await configApi.list())
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Failed to load printers')
    }
  }

  useEffect(() => {
    configApi.types().then(setTypes).catch(() => {})
    refresh()
  }, [])

  function startAdd() {
    const firstType = Object.keys(types)[0] ?? 'moonraker'
    setForm({ id: '', name: '', type: firstType, camera_url: '' })
    setIsNew(true)
    setError(null)
  }

  function startEdit(p: PrinterConfig) {
    const clean: PrinterConfig = { ...p, camera_url: '' }
    for (const k of SECRET_KEYS) if (clean[k] === '***') clean[k] = ''
    setForm(clean)
    setIsNew(false)
    setError(null)
  }

  async function submit() {
    if (!form) return
    setBusy(true)
    setError(null)
    try {
      if (isNew) await configApi.add(form)
      else await configApi.update(form.id, form)
      setForm(null)
      await refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Save failed')
    } finally {
      setBusy(false)
    }
  }

  async function remove(id: string) {
    setBusy(true)
    setError(null)
    try {
      await configApi.remove(id)
      await refresh()
    } catch (e) {
      setError(e instanceof Error ? e.message : 'Delete failed')
    } finally {
      setBusy(false)
    }
  }

  const fields = form ? (types[form.type]?.fields ?? []) : []

  return (
    <div className="modal" onClick={onClose}>
      <div
        className="modal__panel"
        role="dialog"
        aria-modal="true"
        aria-label="Printer settings"
        onClick={(e) => e.stopPropagation()}
      >
        <header className="modal__head">
          <h2 className="modal__title">Printers</h2>
          <button className="btn btn--ghost" onClick={onClose}>
            Close
          </button>
        </header>

        {error && (
          <p className="card__error" role="alert">
            {error}
          </p>
        )}

        {!form ? (
          <>
            <ul className="plist">
              {printers.map((p) => (
                <li className="plist__row" key={p.id}>
                  <div className="plist__id">
                    <span className="plist__name">{p.name}</span>
                    <span className="plist__meta">
                      {types[p.type]?.label ?? p.type}
                      {p.host ? ` · ${p.host}` : ''}
                      {p.camera_stream ? ' · 📷' : ''}
                    </span>
                  </div>
                  <div className="plist__actions">
                    <button className="btn" onClick={() => startEdit(p)} disabled={busy}>
                      Edit
                    </button>
                    <button
                      className="btn btn--danger"
                      onClick={() => remove(p.id)}
                      disabled={busy}
                    >
                      Delete
                    </button>
                  </div>
                </li>
              ))}
              {printers.length === 0 && <li className="plist__empty">No printers yet.</li>}
            </ul>
            <button className="btn btn--primary" onClick={startAdd}>
              + Add printer
            </button>
          </>
        ) : (
          <form
            className="pform"
            onSubmit={(e) => {
              e.preventDefault()
              submit()
            }}
          >
            <label className="pform__field">
              <span>ID</span>
              <input
                value={form.id}
                disabled={!isNew}
                placeholder="e.g. neptune4"
                onChange={(e) => setForm({ ...form, id: e.target.value })}
                required
              />
            </label>
            <label className="pform__field">
              <span>Name</span>
              <input
                value={form.name}
                onChange={(e) => setForm({ ...form, name: e.target.value })}
                required
              />
            </label>
            <label className="pform__field">
              <span>Type</span>
              <select
                value={form.type}
                disabled={!isNew}
                onChange={(e) => setForm({ ...form, type: e.target.value })}
              >
                {Object.entries(types).map(([k, v]) => (
                  <option key={k} value={k}>
                    {v.label}
                  </option>
                ))}
              </select>
            </label>

            {fields.map((f) => (
              <label className="pform__field" key={f.key}>
                <span>{f.label}</span>
                <input
                  type={f.type === 'number' ? 'number' : f.secret ? 'password' : 'text'}
                  value={form[f.key] ?? (f.default ?? '')}
                  placeholder={f.secret && !isNew ? 'leave blank to keep current' : ''}
                  onChange={(e) =>
                    setForm({
                      ...form,
                      [f.key]: f.type === 'number' ? Number(e.target.value) : e.target.value,
                    })
                  }
                  required={f.required && isNew}
                />
              </label>
            ))}

            <label className="pform__field">
              <span>Camera URL (optional)</span>
              <input
                value={form.camera_url ?? ''}
                placeholder="rtsps://…  — UniFi feed for a printer with no built-in camera"
                onChange={(e) => setForm({ ...form, camera_url: e.target.value })}
              />
            </label>

            <div className="pform__actions">
              <button type="submit" className="btn btn--primary" disabled={busy}>
                {busy ? '…' : isNew ? 'Add printer' : 'Save'}
              </button>
              <button
                type="button"
                className="btn btn--ghost"
                onClick={() => setForm(null)}
                disabled={busy}
              >
                Cancel
              </button>
            </div>
          </form>
        )}
      </div>
    </div>
  )
}
