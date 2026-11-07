import { useMemo, useState } from 'react'
import Card from '../../components/common/Card'
import DeviceSummaryCard from './DeviceSummaryCard'
import { buildDeviceOverview, FAMILIES } from './deviceOverview'

export default function DashboardPage({ config, runtime, connection, onNavigate }) {
  const [search, setSearch] = useState('')
  const [family, setFamily] = useState('all')
  const [attentionOnly, setAttentionOnly] = useState(false)
  const devices = useMemo(() => buildDeviceOverview(config, runtime), [config, runtime])
  const schedule = runtime.scheduling || {}
  const state = schedule.state || 'IDLE'
  const attention = devices.filter((device) => device.attention).length
  const query = search.trim().toLowerCase()
  const filtered = devices.filter((device) => (family === 'all' || device.family === family) && (!attentionOnly || device.attention) &&
    (!query || `${device.title} ${device.source} ${device.status} ${device.detail}`.toLowerCase().includes(query)))
  const updated = connection.lastUpdated ? new Date(connection.lastUpdated).toLocaleTimeString() : 'Awaiting snapshot'

  return <div className="page-grid overview-page">
    <Card title="Live Overview" subtitle="All device values and scheduling state. Updates automatically while you run a test."
      actions={<span className={`overview-badge ${connection.stale ? 'is-warning' : 'is-live'}`} role="status">{connection.stale ? 'Waiting for fresh data' : 'Receiving snapshots'}</span>}>
      <div className="overview-summary">
        <div><strong>{devices.length}</strong><span>Devices</span></div>
        <div><strong>{attention}</strong><span>Need attention</span></div>
        <div><strong>{state.replaceAll('_', ' ')}</strong><span>Scheduling state</span></div>
        <div><strong>{schedule.applied_row >= 0 ? `${schedule.applied_row + 1} / ${schedule.row_count}` : '—'}</strong><span>Last fully applied row</span></div>
        <div><strong>{schedule.step == null ? '—' : `S${schedule.step}`}</strong><span>{schedule.kind || 'Current step'}</span></div>
      </div>
      {schedule.row_count > 0 ? <progress className="overview-progress" value={Math.max(0, (schedule.applied_row ?? -1) + 1)} max={schedule.row_count} aria-label="Recorded rows applied" /> : null}
      <div className="overview-run-details">
        <span>Snapshot received: <strong>{updated}</strong></span>
        <span>Feed: <strong>{schedule.owns_outputs ? schedule.reachable ? 'Reachable' : 'Unreachable' : 'Connects when prepared'}</strong></span>
        <span>Speed: <strong>{schedule.factor ? `×${schedule.factor}` : '—'}</strong></span>
        <span>Last output apply: <strong>{schedule.applied_at ? new Date(schedule.applied_at).toLocaleTimeString() : '—'}</strong></span>
        <button className="button-secondary" onClick={() => onNavigate('scheduling')}>Open Scheduling</button>
      </div>
      {schedule.report ? <p className="overview-detail">{schedule.report.name} · {schedule.run_id || 'Awaiting fresh Controller run'} · recorded time {schedule.timestamp || '—'}</p> : null}
      {schedule.reason || schedule.output_failed ? <p className="sync-alert is-error" role="alert">{schedule.reason || 'Output application failed; some devices may have received a partial row. Check the run log.'}</p> : null}
      {schedule.feed_error ? <p className="sync-alert is-warning">Controller feed: {schedule.feed_error}</p> : null}
      <p className="overview-detail">RTD temperatures are ladder estimates. Pump and wired heat-pump values are emulator state. Mocker values show the last successful push; controller writes are listed separately. — means unavailable.</p>
    </Card>

    <div className="overview-toolbar" role="search" aria-label="Filter devices">
      <label>Find device<input type="search" value={search} onChange={(event) => setSearch(event.target.value)} placeholder="Name, ID, adapter, source…" /></label>
      <label>Device family<select value={family} onChange={(event) => setFamily(event.target.value)}><option value="all">All families ({devices.length})</option>{FAMILIES.map(([id, label]) => <option key={id} value={id}>{label} ({devices.filter((d) => d.family === id).length})</option>)}</select></label>
      <label className="overview-check"><input type="checkbox" checked={attentionOnly} onChange={(event) => setAttentionOnly(event.target.checked)} />Needs attention ({attention})</label>
      <span className="overview-detail">Showing {filtered.length} of {devices.length}</span>
    </div>
    {filtered.length ? FAMILIES.map(([id, label]) => {
      const group = filtered.filter((device) => device.family === id)
      return group.length ? <section key={id} className="overview-family" aria-labelledby={`family-${id}`}><h2 id={`family-${id}`}>{label}<span>{group.length}</span></h2><div className={`overview-device-grid${id === 'rtd' ? ' is-compact' : ''}`}>{group.map((device) => <DeviceSummaryCard key={device.key} device={device} stale={connection.stale} />)}</div></section> : null
    }) : <p className="overview-empty">No devices match these filters.</p>}
  </div>
}
