/**
 * Pure derivations for the ClimateMaster mocker page.
 *
 * Split out of the JSX so it can be tested with node:test, matching
 * deviceOverview.js and configEditing.js. Nothing here fetches or renders.
 *
 * The rule every function below exists to enforce: a point the mocker calls
 * unreadable is shown as unreadable. It is never filled with a default, a zero
 * or the last number we happened to push. A frozen plausible number is the one
 * failure mode that makes a replay lie about what Controller could see.
 */

/** Binary points whose true/false reads wrong as "On"/"Off". [true, false]. */
const BINARY_LABELS = {
  cc_mode: ['Leaving water (LWT)', 'Entering water (EWT)'],
  hc_mode: ['Leaving water (LWT)', 'Entering water (EWT)'],
  // The coil is a relay contact -- ON means the contact is CLOSED, which starts
  // the pump. Labelling the contact ("Open"/"Closed") reads backwards against a
  // ball valve, where open means flowing. Name what the operator is deciding:
  // whether the pump runs. Neither label claims water is actually moving.
  source_pump: ['Started', 'Stopped'],
  load_pump: ['Started', 'Stopped'],
}

export const STATUS_LABELS = {
  readable: 'Readable',
  unreadable: 'Unreadable',
  dark: 'Never set',
  unknown: 'No reading',
}

export const DARK_NOTE =
  'These points have no column in the recording, so the emulator never pushes them. ' +
  'They answer every Controller read with no_response "never set" for the whole run. ' +
  'A pass/fail condition written against one of these is not being tested — it is reading an unreadable point.'

/**
 * Structural first, live second.
 *
 * `dark` outranks everything because it is a property of the recording, not of
 * the connection: a measured point with no CSV column stays dark even when the
 * mocker is healthy, and must keep saying so when the mocker is unreachable.
 */
export function pointStatus(point) {
  if (!point) return 'unknown'
  if (point.class === 'measured' && !point.replayable) return 'dark'
  if (!point.live) return 'unknown'
  if (point.unreadable) return 'unreadable'
  return 'readable'
}

export function formatUnit(unit) {
  if (!unit) return ''
  if (/^degF/.test(unit)) return '°F'
  if (/^degC/.test(unit)) return '°C'
  return ''
}

function formatNumber(value) {
  if (!Number.isFinite(value)) return String(value)
  return value.toLocaleString(undefined, { maximumFractionDigits: 2 })
}

/**
 * The value as the operator should read it.
 *
 * Prefers `display_value`, which the backend computed with the write log's own
 * vocabulary — notably cm.power, where `emergency_shutdown: true` means
 * *shutdown*. Reading that boolean straight through reports a shut-down unit as
 * started, and it passes a wire check backwards.
 */
export function formatPointValue(point) {
  const status = pointStatus(point)
  // The mocker's own reason beats a generic label: on a replayed point "expired"
  // means the scheduler stalled, while "never set" means it has not pushed yet.
  if (status === 'unreadable') return `Unreadable · ${point.unreadable_reason || 'no reason given'}`
  if (status !== 'readable') return STATUS_LABELS[status]
  const raw = point.display_value !== undefined && point.display_value !== null ? point.display_value : point.value
  if (raw === null || raw === undefined) return STATUS_LABELS.unknown
  if (typeof raw === 'boolean') {
    const labels = BINARY_LABELS[point.point]
    if (labels) return raw ? labels[0] : labels[1]
    return raw ? 'On' : 'Off'
  }
  if (typeof raw === 'number') {
    const unit = formatUnit(point.unit)
    return unit ? `${formatNumber(raw)} ${unit}` : formatNumber(raw)
  }
  return String(raw)
}

/** Seconds of validity left, or why there are none. */
export function formatExpiry(point) {
  const status = pointStatus(point)
  if (status === 'dark') return point.unreadable_reason || 'never set'
  if (status === 'unknown') return '—'
  if (status === 'unreadable') return point.unreadable_reason || 'unreadable'
  const seconds = point.expires_in_s
  if (seconds === null || seconds === undefined || !Number.isFinite(Number(seconds))) return '—'
  return `${Number(seconds).toFixed(1)} s left`
}

/** Who last wrote it, as the mocker reports it. */
export function formatWriter(point) {
  if (!point?.live || !point.last_writer) return '—'
  const age = Number(point.last_write_age_s)
  return Number.isFinite(age) ? `${point.last_writer} · ${age.toFixed(1)} s ago` : point.last_writer
}

/** What this run's write tap saw for a command point, if anything. */
export function formatObservedWrite(point) {
  const observed = point?.observed_write
  if (!observed) return null
  const value = typeof observed.value === 'boolean' ? (observed.value ? 'true' : 'false') : String(observed.value)
  return `seq ${observed.seq} · ${value}`
}

/**
 * Measured points split into the two that are replayed and the rest that are not.
 * The second list is the honest size of what a ClimateMaster replay proves.
 */
export function splitMeasured(device) {
  const measured = device?.measured || []
  return {
    replayed: measured.filter((point) => point.replayable),
    dark: measured.filter((point) => !point.replayable),
  }
}

/** Command points that carry a scheduler actuator id, in actuator order. */
export function actuatorCommands(device) {
  return (device?.commands || [])
    .filter((point) => point.actuator)
    .sort((a, b) => a.actuator.localeCompare(b.actuator))
}

/** Command points with no actuator behind them: real Controller traffic, never a step. */
export function nonActuatorCommands(device) {
  return (device?.commands || []).filter((point) => !point.actuator)
}

/**
 * One line about the connection, plus the chips worth putting beside it.
 * `state` drives the banner styling only; the text must stand on its own.
 */
export function connectionSummary(view) {
  if (!view) return { state: 'down', label: 'Loading', detail: '', chips: [] }
  const chips = [
    { label: 'Mocker', value: view.url || '—' },
    { label: 'Contract', value: view.contract === null || view.contract === undefined ? '—' : String(view.contract) },
    { label: 'Boot id', value: view.boot_id || '—' },
    { label: 'Families served', value: (view.served_families || []).join(', ') || '—' },
    { label: 'Active run', value: view.run?.run_id || 'none' },
  ]
  if (!view.climate_master_served && !view.circulation_served) {
    return { state: 'down', label: 'ClimateMaster is not assigned to the mocker', detail: view.error || '', chips }
  }
  if (!view.reachable) {
    return { state: 'down', label: 'Mocker unreachable', detail: view.error || '', chips }
  }
  if (!view.contract_ok) {
    return {
      state: 'warn',
      label: `Contract mismatch: mocker speaks ${view.contract}, this emulator speaks ${view.contract_expected}`,
      detail: view.error || '',
      chips,
    }
  }
  if (view.error) return { state: 'warn', label: view.error, detail: '', chips }
  return { state: 'ok', label: 'Connected', detail: '', chips }
}
