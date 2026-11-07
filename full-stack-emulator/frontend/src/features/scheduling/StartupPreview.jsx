import { useEffect, useState } from 'react'
import Card from '../../components/common/Card'

const CIRCULATION = ['cm_circulation.1.source_pump', 'cm_circulation.1.load_pump',
  'cm_circulation.2.source_pump', 'cm_circulation.2.load_pump']

export default function StartupPreview({ startup, config, disabled, onConfigChange }) {
  const [draft, setDraft] = useState(config.startup_bindings || {})
  const [saving, setSaving] = useState(false)
  const [error, setError] = useState('')
  useEffect(() => { setDraft(config.startup_bindings || {}) }, [config.startup_bindings])
  const changed = JSON.stringify(draft) !== JSON.stringify(config.startup_bindings || {})
  const choices = (entry) => {
    const kind = entry.role.split('.')[1].slice(0, 2).toLowerCase()
    const devices = ['cv', 'ov'].includes(kind) ? (config.valves?.ball_valves || [])
      .filter((v) => v.profile_type === kind)
      .map((v) => [`valve:${v.id}`, `${v.name} (${v.id})`]) : [
      ...(config.grundfos?.devices || []).map((d) => [`pump:${d.pump.id}`, `${d.pump.name} (pump ${d.pump.id})`]),
      ...CIRCULATION.map((key) => [`mocker:${key}`, `Mocker: ${key}`]),
    ]
    return [['', 'Choose a target'], ...devices, ['controller', 'Controller only (no emulator feedback)']]
  }

  // A pump is Started or Stopped, never Open or Closed. The circulation coils
  // are relay contacts, so "closed" there means the pump runs -- the opposite of
  // a ball valve, and the one place this page could mislead.
  const pumpState = (on) => (on ? 'Started' : 'Stopped')

  const baselineOf = (entry) => {
    const target = entry.target || ''
    if (target.startsWith('valve:')) {
      const state = startup.baseline?.[target.slice('valve:'.length)]
      return state === undefined ? null : state ? 'Open' : 'Closed'
    }
    if (target.startsWith('pump:')) {
      const mode = startup.baseline_pumps?.[target.slice('pump:'.length)]?.command_operating_mode
      return mode === undefined ? null : pumpState(mode === 1)
    }
    if (target.startsWith('mocker:')) {
      const state = startup.baseline_commands?.[target.slice('mocker:'.length)]
      return state === undefined ? null : pumpState(state)
    }
    return null
  }

  return <Card title="Baseline and starting state" subtitle={`Recorded time: ${startup.timestamp}`}>
    <p>Prepare starts the configured Grundfos adapter groups, enables BusControl = 1, and writes the baseline below. It writes nothing else: the row-zero state is what Controller&rsquo;s own setup steps have to reach, and the valves follow Controller immediately so those steps have to actually move them.</p>
    <p className="sync-note">Baseline modes are resolved by Controller&rsquo;s naming rule against the same mode documents, so a renamed mode moves both sides together.</p>
    <dl className="sync-metrics">{(startup.baseline_modes || []).map((mode) => <div key={`baseline-${mode.module}`}><dt>{mode.module} baseline</dt><dd>{mode.name}</dd></div>)}</dl>
    <dl className="sync-metrics">{startup.modes.map((mode) => <div key={mode.module}><dt>{mode.module} at row zero</dt><dd>{mode.name}</dd></div>)}</dl>
    <details className="sync-options"><summary>Device presets and editable bindings ({startup.bindings.length})</summary>
      <div className="table-wrap sync-table"><table><thead><tr><th>Mode actuator</th><th>Baseline written</th><th>Row-zero target</th><th>Emulator target</th><th>Check</th></tr></thead><tbody>
        {startup.bindings.map((entry) => {
          const options = choices(entry)
          const target = draft[entry.role] ?? entry.target
          const valve = /\.(CV|OV)/.test(entry.role)
          const baseline = baselineOf(entry)
          return <tr key={entry.role}><td>{entry.role}</td>
            <td>{baseline ?? <span title="Not asserted at baseline; Controller owns it from the start of the run.">&mdash;</span>}</td>
            <td>{valve ? entry.value ? 'Open' : 'Closed' : pumpState(entry.value)}</td>
            <td><select aria-label={`Startup target for ${entry.role}`} disabled={disabled || saving} value={target}
              onChange={(event) => setDraft((current) => ({ ...current, [entry.role]: event.target.value }))}>
              {!options.some(([value]) => value === target) ? <option value={target}>Unknown target: {target}</option> : null}
              {options.map(([value, label]) => <option key={value} value={value}>{label}</option>)}
            </select></td><td>{entry.error || entry.name}</td></tr>
        })}
      </tbody></table></div>
      <button disabled={disabled || saving || !changed || !onConfigChange} onClick={async () => {
        setSaving(true); setError('')
        try { await onConfigChange({ ...config, startup_bindings: draft }) }
        catch (exception) { setError(exception.message || 'Unable to save startup bindings') }
        finally { setSaving(false) }
      }}>{saving ? 'Saving...' : 'Save startup bindings'}</button>
      <p>Bindings use device IDs, so card names can change. After saving bindings, validate the dataset again. Baseline writes valve positions and Grundfos pump stops. A dash means nothing is asserted for that actuator and Controller owns it from the start.</p>
      {error ? <p role="alert" className="error-text">{error}</p> : null}
    </details>
    {Object.keys(startup.baseline_commands || {}).length || Object.keys(startup.commands || {}).length
      ? <details className="sync-options"><summary>Mocker command points ({Object.keys({ ...startup.baseline_commands, ...startup.commands }).length})</summary>
        <p>Only the baseline column is written, once, before the run. A seeded value carries no <code>last_writer</code>, so anything the mocker reports with one came from Controller. Row-zero values are shown for comparison and are never sent: Controller commands its way there.</p>
        <div className="table-wrap sync-table"><table><thead><tr><th>Command</th><th>Baseline written</th><th>Row-zero target</th></tr></thead><tbody>
          {Object.keys({ ...startup.baseline_commands, ...startup.commands }).sort().map((key) => {
            const baseline = startup.baseline_commands?.[key]
            const target = startup.commands?.[key]
            const show = (name, value) => (name.startsWith('cm_circulation.') && typeof value === 'boolean'
              ? pumpState(value) : String(value))
            return <tr key={key}><td>{key}</td>
              <td>{baseline === undefined ? <span title="Left empty; the mocker reports no value until Controller writes it.">&mdash;</span> : show(key, baseline)}</td>
              <td>{target === undefined ? <span>&mdash;</span> : show(key, target)}</td></tr>
          })}
        </tbody></table></div>
      </details> : null}
  </Card>
}
