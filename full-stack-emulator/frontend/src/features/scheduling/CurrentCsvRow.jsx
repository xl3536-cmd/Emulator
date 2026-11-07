import { useState } from 'react'
import Card from '../../components/common/Card'

const GROUPS = [
  ['all', 'All columns'],
  ['setup', 'Modes & tanks'],
  ['temperature', 'Temperatures'],
  ['pump', 'Pumps'],
  ['heatpump', 'Heat pumps'],
  ['safety', 'Safety'],
  ['other', 'Other'],
]

const MODE_LABELS = {
  TESH_Control_Mode: 'TES hot mode',
  TESC_Control_Mode: 'TES cold mode',
  NORD_Control_Mode: 'Nordic mode',
  CM_Control_Mode: 'ClimateMaster mode',
}

function columnGroup(column) {
  if (/_Control_Mode$/i.test(column) || /^TES\d+_Connected$/i.test(column)) return 'setup'
  if (/^T\d+[a-z]*$/i.test(column)) return 'temperature'
  if (/_SP\d+_/i.test(column)) return 'pump'
  if (/^(ARC|CM)\d+_/i.test(column)) return 'heatpump'
  if (/_(Leak|Level)_/i.test(column)) return 'safety'
  return 'other'
}

function displayValue(value) {
  return value == null || value === '' ? 'Unavailable' : String(value)
}

export default function CurrentCsvRow({ status = {} }) {
  const [search, setSearch] = useState('')
  const [group, setGroup] = useState('all')
  const row = status.csv_row
  const entries = Object.entries(row?.values || {})
  const state = status.state || 'IDLE'
  const currentColumn = status.report?.step_map?.find((segment) => segment.step === status.step)?.expect?.column
  const priorityColumns = [...new Set([
    currentColumn,
    ...entries.filter(([column]) => Object.hasOwn(MODE_LABELS, column)).map(([column]) => column),
    ...entries.filter(([column]) => /_SP\d+_Flow$/i.test(column)).map(([column]) => column),
  ].filter((column) => column && Object.hasOwn(row?.values || {}, column)))]
  const summaryColumns = (priorityColumns.length ? priorityColumns : entries
    .filter(([, value]) => value !== row?.timestamp).map(([column]) => column)).slice(0, 8)
  const query = search.trim().toLowerCase()
  const counts = entries.reduce((result, [column]) => {
    const key = columnGroup(column)
    result[key] = (result[key] || 0) + 1
    return result
  }, {})
  const filtered = entries.filter(([column, value]) => {
    const readableColumn = column.replaceAll('_', ' ').replace(/([a-z])([A-Z])/g, '$1 $2')
    return (group === 'all' || columnGroup(column) === group) &&
      (!query || `${column} ${readableColumn} ${displayValue(value)}`.toLowerCase().includes(query))
  })

  return <Card title="Current CSV row"
    subtitle="Recorded reference values. Live device outputs can differ during setup, pump stops, or valve travel."
    actions={row ? <span className={`sync-state sync-state-${state.toLowerCase()}`}>{state.replaceAll('_', ' ')}</span> : null}>
    {row ? <>
      <div className="sync-row-position">
        <strong>Row {row.index + 1} of {status.row_count}</strong>
        <span className="sync-row-time">{row.timestamp}</span>
        <span>CSV index {row.index}{status.step != null ? ` · Step S${status.step}` : ''}</span>
        {status.report?.csv_filename ? <span className="sync-row-filename" title={status.report.csv_filename}>{status.report.csv_filename}</span> : null}
      </div>
      {status.output_failed ? <p className="sync-alert is-warning">Showing the last complete row. The latest output attempt failed.</p> : null}
      <dl className="sync-row-strip" aria-label="Key recorded values">
        {summaryColumns.map((column) => <div key={column} className={column === currentColumn ? 'is-current-column' : ''}>
          <dt>{MODE_LABELS[column] || column.replaceAll('_', ' ')}</dt>
          <dd title={displayValue(row.values[column])}>{displayValue(row.values[column])}</dd>
        </div>)}
      </dl>
      <details className="sync-row-browser">
        <summary>Browse all {entries.length} columns</summary>
        <label className="sync-row-search">
          Find a column or value
          <input type="search" value={search} onChange={(event) => setSearch(event.target.value)}
            placeholder="For example: T31, Pump_8_Flow, operating mode" />
        </label>
        <div className="sync-row-groups" role="group" aria-label="Filter CSV columns">
          {GROUPS.filter(([key]) => key === 'all' || counts[key]).map(([key, label]) =>
            <button type="button" key={key} className="button-secondary" aria-pressed={group === key}
              onClick={() => setGroup(key)}>{label}<span>{key === 'all' ? entries.length : counts[key]}</span></button>)}
        </div>
        <p className="sync-caption" role="status">{filtered.length} of {entries.length} columns{currentColumn ? ' · Current step column is highlighted' : ''}</p>
        {filtered.length ? <dl className="sync-row-values" aria-label="Current recorded row values" tabIndex={0}>
          {filtered.map(([column, value]) => <div key={column} className={column === currentColumn ? 'is-current-column' : ''}>
            <dt>{column}</dt>
            <dd className={value == null || value === '' ? 'is-unavailable' : ''}>{displayValue(value)}</dd>
          </div>)}
        </dl> : <p className="sync-caption">No columns match. Try another group or search.</p>}
      </details>
    </> : <p className="sync-caption">{status.row_count > 0 ? 'Waiting for the first complete row.' : 'Prepare a replay to see its current CSV values here.'}</p>}
  </Card>
}
