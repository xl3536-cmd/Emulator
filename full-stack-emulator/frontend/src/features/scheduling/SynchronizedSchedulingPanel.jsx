import { useEffect, useState } from 'react'
import Card from '../../components/common/Card'
import StartupPreview from './StartupPreview'
import SchedulingFilePicker from './SchedulingFilePicker'
import CurrentCsvRow from './CurrentCsvRow'

const ACTIVE = new Set(['PREPARING', 'LOADED', 'ARMED', 'MOVING', 'HOLDING', 'TEARDOWN', 'DONE', 'OUT_OF_SYNC'])

export default function SynchronizedSchedulingPanel({ config = {}, onConfigChange, status = {}, draft = {}, onDraftChange, onPreview, onPrepare, onStop, onClear, onDownloadLog, onOpenOverview }) {
  const [source, setSource] = useState(draft.source || null)
  const [accelerated, setAccelerated] = useState(draft.accelerated || null)
  const [csv, setCsv] = useState(draft.csv || null)
  const [exclusions, setExclusions] = useState(draft.exclusions || '')
  const [legacyIdentity, setLegacyIdentity] = useState(draft.legacyIdentity || false)
  const [preserveFaults, setPreserveFaults] = useState(draft.preserveFaults || false)
  const [resetMocker, setResetMocker] = useState(draft.resetMocker || false)
  const [preview, setPreview] = useState(null)
  const [busy, setBusy] = useState(false)
  const [loadingFiles, setLoadingFiles] = useState({})
  const controlsBusy = busy || Object.values(loadingFiles).some(Boolean)
  const [error, setError] = useState('')
  const [notice, setNotice] = useState('')
  const state = status.state || 'IDLE'
  const owns = ACTIVE.has(state) && status.row_count > 0
  const report = owns ? status.report : preview
  const segments = report?.step_map || []
  const gate = status.gate?.hash ? status.gate : report?.gate
  const rows = status.row_count || report?.row_count || 0

  useEffect(() => {
    setPreview(null); setError(''); setNotice('')
    onDraftChange?.({ source, accelerated, csv, exclusions, legacyIdentity, preserveFaults, resetMocker })
  }, [source, accelerated, csv, exclusions, legacyIdentity, preserveFaults, resetMocker, onDraftChange])

  useEffect(() => { setPreview(null) }, [config.startup_bindings])

  const fileLoading = (slot, reading) => {
    setLoadingFiles((current) => ({ ...current, [slot]: reading }))
    if (reading) { setPreview(null); setError(''); setNotice('') }
  }

  const payload = () => ({
    source_filename: source.name, source_yaml: source.text,
    csv_filename: csv.name, csv_text: csv.text,
    run_filename: accelerated?.name || null, run_yaml: accelerated?.text || null,
    excluded_rtd: exclusions.split(',').map((s) => s.trim()).filter(Boolean),
    legacy_identity: legacyIdentity,
    preserve_mocker_faults: preserveFaults, reset_mocker: resetMocker,
  })
  const action = async (work, message) => {
    setBusy(true); setError(''); setNotice('')
    try { await work(); setNotice(message) } catch (err) { setError(err.message || 'Scheduling action failed') } finally { setBusy(false) }
  }

  return <div className="page-grid sync-scheduler">
    <Card title="Synchronized test replay" subtitle="Map a recorded CSV to the source procedure, then prepare the rig before starting a fresh Controller run. Each step holds at its boundary until Controller confirms completion."
      actions={<span className={`sync-state sync-state-${state.toLowerCase()}`} role="status">{state.replaceAll('_', ' ')}</span>}>
      <div className="sync-file-grid">
        <SchedulingFilePicker label="1. Source procedure" accept=".yaml,.yml" value={source} onLoadingChange={(reading) => fileLoading('source', reading)} onChange={setSource} onError={setError} disabled={controlsBusy || owns} />
        <SchedulingFilePicker label="2. Recorded measurements" accept=".csv" value={csv} onLoadingChange={(reading) => fileLoading('csv', reading)} onChange={setCsv} onError={setError} disabled={controlsBusy || owns} />
        <SchedulingFilePicker label="3. Accelerated procedure (optional)" accept=".yaml,.yml" value={accelerated} onLoadingChange={(reading) => fileLoading('accelerated', reading)} onChange={setAccelerated} onError={setError} disabled={controlsBusy || owns} />
      </div>
      {accelerated && !owns ? <button className="button-secondary" disabled={controlsBusy} onClick={() => setAccelerated(null)}>Use source timing (×1)</button> : null}
      <details className="sync-options"><summary>Output selection and compatibility</summary>
        <label><span>Excluded RTD sensor names, separated by commas</span><input value={exclusions} disabled={controlsBusy || owns} placeholder="For example: T2, T37C" onChange={(event) => setExclusions(event.target.value)} /></label>
        <p>Excluding a sensor retains its manual output. Resistor boards cannot represent an unreadable CSV cell; preview identifies any exclusions needed. Conditions still use the original recorded readings.</p>
        <label className="sync-checkbox"><input type="checkbox" checked={legacyIdentity} disabled={controlsBusy || owns} onChange={(event) => setLegacyIdentity(event.target.checked)} /><span>Allow an older feed without RUN_START hashes using exact procedure text. The cross-system conformance gate will not be enforced.</span></label>
        <label className="sync-checkbox"><input type="checkbox" checked={preserveFaults} disabled={controlsBusy || owns} onChange={(event) => setPreserveFaults(event.target.checked)} /><span>Preserve mocker fault rules for a fault-injection test. Otherwise preparation clears old rules.</span></label>
        <label className="sync-checkbox"><input type="checkbox" checked={resetMocker} disabled={controlsBusy || owns} onChange={(event) => setResetMocker(event.target.checked)} /><span>Reset mocker points during preparation. Available first-row command values and mode presets are initialized once; missing commands remain unreadable.</span></label>
      </details>
      <div className="button-row sync-actions">
        <button disabled={controlsBusy || owns || !source || !csv} onClick={() => action(async () => setPreview(await onPreview(payload())), 'Preview complete. Review the step map and output bindings.')}>Validate &amp; preview</button>
        <button disabled={controlsBusy || owns || !preview?.valid} onClick={() => action(() => onPrepare(payload()), 'Rig prepared on row 0. Start the matching procedure on Controller.')}>Prepare synchronized run</button>
        <button className="button-secondary" disabled={controlsBusy || !owns || ['OUT_OF_SYNC', 'DONE'].includes(state)} onClick={() => action(onStop, 'Playback stopped; the last row remains applied. Stop Controller before clearing.')}>Stop &amp; hold</button>
        <button className="button-secondary" disabled={controlsBusy || !owns} onClick={() => action(onClear, 'Synchronized outputs released. Manual control is available.')}>Clear &amp; release</button>
        <button className="button-secondary" disabled={controlsBusy || !status.log_path} onClick={() => action(onDownloadLog, 'Sync log downloaded.')}>Download run log</button>
      </div>
      {busy ? <p role="status">Working…</p> : null}
      {error ? <p className="sync-alert is-error" role="alert">{error}</p> : null}
      {notice ? <p role="status">{notice}</p> : null}
      {/* OUT_OF_SYNC is frozen and will not resume; only Clear ends it. Calling
          that "holding" reads like the normal paused state and hid a dead session. */}
      {status.reason ? <div className="sync-alert is-error" role="alert">
        <strong>{state === 'OUT_OF_SYNC' ? 'Replay stopped — clear and start a fresh run:' : 'Replay is holding:'}</strong> {status.reason}
      </div> : null}
      {status.feed_error ? <p className="sync-alert is-warning" role="status">Controller feed: {status.feed_error}</p> : null}
      {gate?.enforced === false || legacyIdentity ? <p className="sync-alert is-warning">GATE NOT ENFORCED for feeds without RUN_START hashes.</p> : null}
      {(report?.blockers || []).length ? <div className="sync-alert is-error"><strong>Resolve before preparing</strong><ul>{report.blockers.map((item) => <li key={item}>{item}</li>)}</ul></div> : null}
      <dl className="sync-metrics">
        <div><dt>Controller feed</dt><dd>{owns ? status.reachable ? 'Reachable' : 'Unreachable' : 'Connects on prepare'}</dd></div>
        <div><dt>Run</dt><dd>{status.run_id || 'Awaiting fresh run'}</dd></div>
        <div><dt>Current step</dt><dd>{status.step == null ? '—' : `S${status.step} · ${status.kind || 'awaiting teardown'}`}</dd></div>
        <div><dt>Recorded row</dt><dd>{owns ? status.applied_row >= 0 ? `${status.applied_row + 1} / ${rows}` : 'Awaiting first output' : `${rows} rows`}</dd></div>
        <div><dt>Data speed</dt><dd>{(status.factor || report?.factor) ? `×${status.factor || report.factor} · ${60 / (status.factor || report.factor)} s / row` : 'From procedure'}</dd></div>
        <div><dt>Shared cases</dt><dd>{gate?.hash ? gate.passed ? `${Object.values(gate.counts || {}).reduce((a, b) => a + b, 0)} passed` : 'Failed' : 'Not checked'}</dd></div>
      </dl>
      <p className="sync-caption">{status.timestamp || '60-second recorded cadence'}{status.last_feed_seq != null ? ` · Feed SEQ ${status.last_feed_seq}` : ''}{report?.content_hash ? ` · Test ${report.content_hash}` : ''}</p>
      {status.settings ? <details className="sync-options"><summary>Connections and ownership</summary>
        <dl><dt>Controller</dt><dd>{status.settings.controller_base_url}</dd><dt>Mocker</dt><dd>{status.settings.mocker_url}</dd><dt>Mocked families</dt><dd>{status.settings.mocker_families?.join(', ') || 'None'}</dd><dt>Library</dt><dd>{status.settings.library_path}</dd></dl>
        <p>Recorded measurements drive RTDs, Grundfos inputs and selected heat-pump measurements. Controller owns commands and their echoes. Grundfos and mocked heat pumps use write evidence. Backend settings and hardwired valve modes use explicitly labelled feed dispatch evidence.</p>
      </details> : null}
    </Card>

    <CurrentCsvRow status={status} />
    {report?.startup ? <StartupPreview startup={report.startup} config={config} disabled={controlsBusy || owns} onConfigChange={onConfigChange} /> : null}
    <button className="button-secondary overview-shortcut" onClick={onOpenOverview}>View all device values in Live Overview</button>
    {report ? <Card title="Step map" subtitle={`${report.name} · ${segments.length} steps · row numbers below start at zero`}>
      {(report.warnings || []).length ? <details className="sync-alert is-warning"><summary>{report.warnings.length} mapping notices</summary><ul>{report.warnings.map((warning) => <li key={warning}>{warning}</li>)}</ul></details> : null}
      <div className="table-wrap sync-table"><table><thead><tr><th>Step</th><th>Kind</th><th>Recorded rows</th><th>Hold</th><th>Evidence used to map</th></tr></thead><tbody>
        {segments.map((segment) => <tr key={segment.step} className={owns && status.step === segment.step ? 'sync-current-step' : ''} aria-current={owns && status.step === segment.step ? 'step' : undefined}>
          <td>S{segment.step}</td><td>{segment.kind}</td><td>{segment.first_row == null ? `0${segment.lead_in_rows ? ` · skips ${segment.lead_in_rows} lead-in` : ''}` : `${segment.first_row}–${segment.last_row}`}</td><td>{segment.hold_row}</td><td>{segment.found_by}</td>
        </tr>)}
      </tbody></table></div>
      <details className="sync-options"><summary>Measurement output bindings ({report.bindings.length})</summary>
        <div className="table-wrap sync-table"><table><thead><tr><th>Output</th><th>Device</th><th>CSV column</th><th>Destination</th><th>Scale</th></tr></thead><tbody>
          {report.bindings.map((binding) => <tr key={`${binding.family}:${binding.device}:${binding.field}`}><td>{binding.family}</td><td>{binding.device}</td><td>{binding.column}</td><td>{binding.field}</td><td>{Number(binding.scale).toPrecision(5)}</td></tr>)}
        </tbody></table></div>
      </details>
    </Card> : null}

    {status.recent?.length ? <Card title="Sync decisions" subtitle="Latest transitions, command evidence and refusals. The downloaded JSONL contains the complete run record.">
      <div className="table-wrap sync-table"><table><thead><tr><th>Event</th><th>Step / row</th><th>Decision</th><th>Details</th></tr></thead><tbody>
        {status.recent.slice(-40).reverse().map((entry, index) => <tr key={`${entry.feed_seq}:${entry.event}:${index}`}><td>{entry.event}</td><td>{entry.step ?? '—'} / {entry.row}</td><td>{entry.decision}</td><td><details><summary>{entry.reason || 'Inspect'}</summary><pre className="sync-detail">{JSON.stringify(entry.detail, null, 2)}</pre></details></td></tr>)}
      </tbody></table></div>
    </Card> : null}
  </div>
}
