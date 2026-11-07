import { useEffect, useState } from 'react'

export default function DeviceNameEditor({ name, onSave, disabled = false }) {
  const [draft, setDraft] = useState(name)
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState('')
  const [saved, setSaved] = useState(false)
  useEffect(() => { setDraft(name) }, [name])

  return <details className="overview-details">
    <summary>Rename card</summary>
    <form className="form-grid compact" onSubmit={async (event) => {
      event.preventDefault()
      setBusy(true); setError(''); setSaved(false)
      try { await onSave(draft); setSaved(true) }
      catch (exception) { setError(exception.message || 'Unable to save card name') }
      finally { setBusy(false) }
    }}>
      <label><span>Card name</span><input required aria-label={`Card name for ${name}`} value={draft}
        disabled={disabled || busy} onChange={(event) => { setDraft(event.target.value); setSaved(false) }} /></label>
      <button disabled={disabled || busy || !draft.trim()}>{busy ? 'Saving...' : 'Save name'}</button>
      {error ? <p className="error-text" role="alert">{error}</p> : null}
      {saved ? <p role="status">Card name saved.</p> : null}
    </form>
  </details>
}
