import { useEffect, useId, useRef, useState } from 'react'
import { readScheduleFile } from './readScheduleFile.js'

export default function SchedulingFilePicker({ label, accept, value, onChange, onError, onLoadingChange, disabled = false }) {
  const input = useRef(null)
  const request = useRef(0)
  const [reading, setReading] = useState(false)
  const [pendingName, setPendingName] = useState('')
  const labelId = useId()
  const filenameId = useId()
  useEffect(() => () => { request.current += 1 }, [])

  return <div className="sync-file-picker" role="group" aria-labelledby={labelId}>
    <span id={labelId}>{label}</span>
    <input ref={input} hidden type="file" accept={accept} aria-label={label} disabled={disabled || reading}
      onChange={async (event) => {
        const control = event.currentTarget
        const file = control.files?.[0]
        // Clear only the hidden native control so the same file can be chosen
        // again. The visible status always comes from the loaded data snapshot.
        control.value = ''
        if (!file) return
        const current = ++request.current
        setPendingName(file.name); setReading(true); onLoadingChange?.(true)
        try {
          const loaded = await readScheduleFile(file, accept)
          if (current === request.current) onChange(loaded)
        } catch (error) {
          if (current === request.current) onError(`${label}: ${error.message || 'Unable to read the selected file'}`)
        } finally {
          if (current === request.current) { setReading(false); onLoadingChange?.(false) }
        }
      }} />
    <div className="sync-file-actions">
      <button type="button" className="button-secondary" disabled={disabled || reading}
        aria-describedby={filenameId} onClick={() => input.current?.click()}>
        {reading ? 'Reading file...' : value ? 'Change file' : 'Choose file'}
      </button>
      <span className={`sync-file-status${value && !reading ? ' is-loaded' : ''}`} role="status">
        {reading ? 'Reading...' : value ? 'Loaded' : 'No file selected'}
      </span>
    </div>
    <small id={filenameId} className="sync-file-name">{reading ? pendingName : value?.name || 'Choose a file to load its contents.'}</small>
  </div>
}
