import { formatValue } from './deviceOverview'

function Metrics({ items, deviceKey }) {
  return <dl className="overview-metrics">{items.map((item) => {
    const formatted = formatValue(item.value, item.unit)
    return <div key={item.label}><dt>{item.label}</dt><dd><span key={`${deviceKey}:${item.label}:${formatted}`} className="overview-value">{formatted}</span></dd></div>
  })}</dl>
}

export default function DeviceSummaryCard({ device, stale = false }) {
  return <article className={`overview-device${device.attention ? ' needs-attention' : ''}${stale ? ' is-stale' : ''}`}>
    <div className="overview-device-heading"><h3>{device.title}</h3><span className={`overview-badge ${device.attention || stale ? 'is-warning' : ''}`}>{stale ? 'Snapshot stale' : device.status}</span></div>
    <p className="overview-source">{device.source}</p>
    <Metrics items={device.metrics} deviceKey={device.key} />
    <p className="overview-detail">{device.detail}</p>
    {device.extra?.length ? <details className="overview-details"><summary>More values ({device.extra.length})</summary><Metrics items={device.extra} deviceKey={device.key} /></details> : null}
  </article>
}
