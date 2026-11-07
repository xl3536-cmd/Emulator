import { useEffect, useState } from 'react'
import { coerceDraftValue } from './configEditing'

const DEFAULT_MUX = { enabled: false, i2c_address: 0x70, detector_channel: 0, feedback_channel: 1 }
const DEFAULT_DETECTOR = { i2c_address: 0x20, i2c_bus: 1, active_low: false, use_internal_pullups: false, enabled: true }
const addressText = (value) => typeof value === 'number' ? `0x${value.toString(16).toUpperCase()}` : value

function createDraft(valves) {
  return {
    i2c_mux: { ...DEFAULT_MUX, ...valves.i2c_mux },
    relay_output_i2c_bus: valves.relay_output_i2c_bus ?? 1,
    relay_detectors: valves.relay_detectors.map((board) => ({ ...board })),
  }
}

export default function RelayHardwareConfigDialog({ config, onConfigChange, onClose }) {
  const [draft, setDraft] = useState(() => createDraft(config.valves))
  const [error, setError] = useState('')
  const [saving, setSaving] = useState(false)

  useEffect(() => {
    setDraft(createDraft(config.valves))
    setError('')
  }, [config.valves])

  const update = (key, value) => {
    setError('')
    setDraft((current) => ({ ...current, [key]: value }))
  }
  const updateBoard = (index, key, value) => {
    update('relay_detectors', draft.relay_detectors.map((board, row) => row === index ? { ...board, [key]: value } : board))
  }
  const addBoard = () => {
    const used = new Set(draft.relay_detectors.map((board) => Number(board.i2c_address)))
    const address = Array.from({ length: 8 }, (_, index) => 0x20 + index).find((item) => !used.has(item))
    if (address === undefined) {
      setError('All MCP23017 addresses 0x20?0x27 are already configured.')
      return
    }
    update('relay_detectors', [...draft.relay_detectors, { ...DEFAULT_DETECTOR, i2c_address: address }])
  }
  const save = async () => {
    setSaving(true)
    setError('')
    try {
      const hardware = {
        i2c_mux: coerceDraftValue(draft.i2c_mux, DEFAULT_MUX, 'Mux'),
        relay_output_i2c_bus: coerceDraftValue(draft.relay_output_i2c_bus, 1, 'Feedback I2C bus'),
        relay_detectors: draft.relay_detectors.map((board, index) => coerceDraftValue(board, DEFAULT_DETECTOR, `Detector ${index + 1}`)),
      }
      await onConfigChange({ ...config, valves: { ...config.valves, ...hardware } })
    } catch (cause) {
      setError(cause.message || 'Hardware configuration update failed')
    } finally {
      setSaving(false)
    }
  }

  return (
    <div className="modal-backdrop">
      <div className="modal-card modal-card-wide">
        <div className="inline-row spread">
          <div>
            <h3>Relay Hardware Configuration</h3>
            <p>Edit the mux and detector boards together. Changes apply when you press Update.</p>
          </div>
          <div className="inline-row wrap">
            <button className="button-secondary" disabled={saving} onClick={save}>{saving ? 'Saving?' : 'Update'}</button>
            <button disabled={saving} onClick={onClose}>Close</button>
          </div>
        </div>
        {error ? <div className="error-text config-error">{error}</div> : null}
        <fieldset disabled={saving}>
          <div className="form-grid">
            <label><span>Use I2C Multiplexer</span><input type="checkbox" checked={draft.i2c_mux.enabled} onChange={(event) => update('i2c_mux', { ...draft.i2c_mux, enabled: event.target.checked })} /></label>
            <label><span>Mux Address</span><input value={addressText(draft.i2c_mux.i2c_address)} onChange={(event) => update('i2c_mux', { ...draft.i2c_mux, i2c_address: event.target.value })} /></label>
            <label><span>Detector Mux Channel (0?7)</span><input type="number" min="0" max="7" value={draft.i2c_mux.detector_channel} onChange={(event) => update('i2c_mux', { ...draft.i2c_mux, detector_channel: event.target.value })} /></label>
            <label><span>Feedback Mux Channel (0?7)</span><input type="number" min="0" max="7" value={draft.i2c_mux.feedback_channel} onChange={(event) => update('i2c_mux', { ...draft.i2c_mux, feedback_channel: event.target.value })} /></label>
            <label><span>Feedback I2C Bus</span><input type="number" min="0" value={draft.relay_output_i2c_bus} onChange={(event) => update('relay_output_i2c_bus', event.target.value)} /></label>
          </div>
          <p>Each detector uses its row's I2C bus. Detector and feedback mux channels must be different.</p>
          <div className="inline-row wrap">
            <button className="button-secondary" onClick={addBoard}>Add Detector Board</button>
            <button className="button-secondary" onClick={() => update('relay_detectors', draft.relay_detectors.map((board) => ({ ...board, enabled: true })))}>Enable All</button>
            <button className="button-secondary" onClick={() => update('relay_detectors', draft.relay_detectors.map((board) => ({ ...board, enabled: false })))}>Disable All</button>
          </div>
          <div className="table-wrap tall">
            <table>
              <thead><tr><th>Address</th><th>I2C Bus</th><th>Enabled</th><th>Active Low</th><th>Internal Pull-ups</th><th /></tr></thead>
              <tbody>
                {draft.relay_detectors.map((board, index) => (
                  <tr key={index}>
                    <td><input aria-label={`Detector ${index + 1} address`} value={addressText(board.i2c_address)} onChange={(event) => updateBoard(index, 'i2c_address', event.target.value)} /></td>
                    <td><input aria-label={`Detector ${index + 1} bus`} type="number" min="0" value={board.i2c_bus} onChange={(event) => updateBoard(index, 'i2c_bus', event.target.value)} /></td>
                    {['enabled', 'active_low', 'use_internal_pullups'].map((key) => (
                      <td key={key}><input aria-label={`Detector ${index + 1} ${key}`} type="checkbox" checked={board[key]} onChange={(event) => updateBoard(index, key, event.target.checked)} /></td>
                    ))}
                    <td><button onClick={() => update('relay_detectors', draft.relay_detectors.filter((_, row) => row !== index))}>Remove</button></td>
                  </tr>
                ))}
              </tbody>
            </table>
          </div>
        </fieldset>
      </div>
    </div>
  )
}
