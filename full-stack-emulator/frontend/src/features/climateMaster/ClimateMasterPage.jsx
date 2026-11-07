import { useEffect, useRef, useState } from 'react'

import Card from '../../components/common/Card'
import {
  DARK_NOTE,
  STATUS_LABELS,
  actuatorCommands,
  connectionSummary,
  formatExpiry,
  formatObservedWrite,
  formatPointValue,
  formatWriter,
  nonActuatorCommands,
  pointStatus,
  splitMeasured,
} from './climateMasterMocker'

// Slow enough not to add meaningful traffic to a running replay, fast enough that
// a point expiring inside its validity window is visibly counting down. Both
// routes behind this are read-only and cursor-free, so polling cannot perturb a run.
const POLL_MS = 2000

function PointTable({ points, showExpiry = false, showObserved = false, actuatorColumn = false }) {
  if (!points.length) return <p className="sync-caption">No points in this group.</p>
  return (
    <div className="table-wrap sync-table">
      <table>
        <thead>
          <tr>
            <th>Point</th>
            <th>Value</th>
            <th>State</th>
            {showExpiry ? <th>Validity</th> : null}
            <th>Last writer</th>
            {showObserved ? <th>Write tap</th> : null}
            <th>{actuatorColumn ? 'Actuator' : 'Key'}</th>
          </tr>
        </thead>
        <tbody>
          {points.map((point) => {
            const status = pointStatus(point)
            return (
              <tr key={point.key}>
                <td>{point.point}</td>
                <td>{formatPointValue(point)}</td>
                <td><span className={`status-chip cm-status cm-status-${status}`}>{STATUS_LABELS[status]}</span></td>
                {showExpiry ? <td>{formatExpiry(point)}</td> : null}
                <td>{formatWriter(point)}</td>
                {showObserved ? <td>{formatObservedWrite(point) || '—'}</td> : null}
                <td className="cm-key">{actuatorColumn ? point.actuator : point.key}</td>
              </tr>
            )
          })}
        </tbody>
      </table>
    </div>
  )
}

function DeviceCard({ device }) {
  const { replayed, dark } = splitMeasured(device)
  const actuators = actuatorCommands(device)
  const others = nonActuatorCommands(device)
  const circulation = device.circulation || []
  const echoes = device.echoes || []

  return (
    <Card
      title={`ClimateMaster ${device.device_id}`}
      subtitle="Values as the mocker holds them right now, not as the emulator last pushed them."
    >
      <h4 className="cm-section-heading">Replayed measurements ({replayed.length})</h4>
      <p className="sync-caption">
        Pushed from the recording in °F, identity mapped. These expire: past their validity window the
        mocker answers Controller with no_response, and Controller&apos;s screen shows <code>--</code> rather than a stale number.
      </p>
      <PointTable points={replayed} showExpiry />

      <h4 className="cm-section-heading">Actuators Controller can write ({actuators.length})</h4>
      <p className="sync-caption">
        Each row is a scheduler actuator id. <strong>cm.power is inverted</strong>: emergency_shutdown true means
        shutdown. The value column already applies that inversion.
      </p>
      <PointTable points={actuators} showObserved actuatorColumn />

      {others.length ? (
        <details className="sync-options">
          <summary>Other Controller writes, which are never steps ({others.length})</summary>
          <p className="sync-caption">
            Legitimate traffic with no actuator behind it — the Low Temp control loop, resets and the pulse
            signal. Expect a burst of these around any Low Temp sequence. They are correct, and the scheduler
            does not turn them into wire-check evidence.
          </p>
          <PointTable points={others} showObserved />
        </details>
      ) : null}

      {circulation.length ? (
        <details className="sync-options">
          <summary>Circulation coils · cm_circulation ({circulation.length})</summary>
          <p className="sync-caption">
            The HVRELAY board is its own family on the same unit. Commands only — there is nothing to push.
            Coil traffic appears on every ClimateMaster power-on and arm as a side effect, not as a step.
          </p>
          <PointTable points={circulation} showObserved />
        </details>
      ) : null}

      {echoes.length ? (
        <details className="sync-options">
          <summary>Setpoint echoes, owned by Controller ({echoes.length})</summary>
          <p className="sync-caption">
            These have a recorded column but the emulator must not push them: during a replay the recorded
            column is a readback of the original run, and verifying a mocked actuator against it would be
            checking the recording against itself.
          </p>
          <PointTable points={echoes} />
        </details>
      ) : null}

      <details className="sync-options cm-dark-block">
        <summary>Dark points — no recording column ({dark.length})</summary>
        <div className="sync-alert is-warning">{DARK_NOTE}</div>
        <PointTable points={dark} />
      </details>
    </Card>
  )
}

export default function ClimateMasterPage({ onLoadMocker }) {
  const [view, setView] = useState(null)
  const [error, setError] = useState(null)
  const [fetchedAt, setFetchedAt] = useState(null)
  const mounted = useRef(true)

  useEffect(() => {
    mounted.current = true
    const load = async () => {
      try {
        const data = await onLoadMocker()
        if (!mounted.current) return
        setView(data)
        setError(null)
        setFetchedAt(new Date())
      } catch (exception) {
        if (!mounted.current) return
        // The backend answers an unreachable mocker with a reachable:false body, so
        // reaching here means the emulator's own API failed. Keep the last view and
        // say it is stale rather than blanking the page.
        setError(exception.message || 'ClimateMaster status unavailable')
      }
    }
    load()
    const timer = setInterval(load, POLL_MS)
    return () => { mounted.current = false; clearInterval(timer) }
  }, [onLoadMocker])

  const summary = connectionSummary(view)
  const counts = view?.counts

  return (
    <div className="page-grid">
      <Card
        title="Controller mocker · ClimateMaster"
        subtitle="Read-only. The emulator never writes a ClimateMaster point from this page; measurements reach the mocker through the scheduler's row push, and commands only through Controller's own BACnet writes."
      >
        <div className={`sync-alert ${summary.state === 'ok' ? 'cm-ok' : summary.state === 'warn' ? 'is-warning' : 'is-error'}`}>
          <strong>{summary.label}</strong>
          {summary.detail ? <div>{summary.detail}</div> : null}
        </div>
        {error ? <div className="sync-alert is-error">Status is stale · {error}</div> : null}
        <div className="stat-grid cm-connection-grid">
          {summary.chips.map((chip) => (
            <div key={chip.label}>
              <div className="metric-label">{chip.label}</div>
              <div className="metric-value cm-chip-value">{chip.value}</div>
            </div>
          ))}
        </div>
        {counts ? (
          <p className="sync-caption">
            {counts.points} ClimateMaster points in the contract · {counts.replayable} replayed from the
            recording · {counts.dark} measured points with no source · {counts.live} reported by the mocker on
            this read.{fetchedAt ? ` Last read ${fetchedAt.toLocaleTimeString()}.` : ''}
          </p>
        ) : null}
      </Card>

      {(view?.devices || []).map((device) => <DeviceCard key={device.device_id} device={device} />)}
    </div>
  )
}
