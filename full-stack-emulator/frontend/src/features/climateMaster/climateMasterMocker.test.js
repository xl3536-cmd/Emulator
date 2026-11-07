import test from 'node:test'
import assert from 'node:assert/strict'

import {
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
} from './climateMasterMocker.js'

const point = (overrides) => ({
  key: 'cm.1.lwt_load',
  family: 'climate_master',
  point: 'lwt_load',
  class: 'measured',
  type: 'analog',
  unit: 'degF, float32 unrounded',
  csv_column: 'CM1_LWT_Load_F',
  replayable: true,
  actuator: null,
  live: true,
  unreadable: false,
  value: 95.2,
  display_value: 95.2,
  expires_in_s: 7.1,
  last_writer: 'emulator',
  last_write_age_s: 1.9,
  observed_write: null,
  unreadable_reason: null,
  ...overrides,
})

test('cm.power inversion survives the trip to the screen', () => {
  // Getting this backwards is silent: a shut-down unit reported as started
  // passes a wire check in the wrong direction.
  const shutdown = point({
    key: 'cm.1.emergency_shutdown', point: 'emergency_shutdown', class: 'command',
    type: 'binary', unit: 'active | inactive', replayable: false, actuator: 'cm.power',
    value: true, display_value: 'shutdown', expires_in_s: null,
  })
  assert.equal(formatPointValue(shutdown), 'shutdown')
  assert.equal(formatPointValue({ ...shutdown, value: false, display_value: 'startup' }), 'startup')
  assert.notEqual(formatPointValue(shutdown), 'On')
})

test('a circulation coil says whether the pump runs, not what the contact does', () => {
  // The coil is a relay contact: ON means CLOSED, which starts the pump. Labelling
  // the contact reads backwards against a ball valve, where open means flowing, and
  // getting it inverted is silent -- a stopped pump reported as started passes the
  // pump-stop gate in the wrong direction.
  const coil = point({
    key: 'cm_circulation.1.source_pump', point: 'source_pump', class: 'command',
    type: 'binary', unit: 'on | off', replayable: false, actuator: null,
    value: true, display_value: null, expires_in_s: null,
  })
  assert.equal(formatPointValue(coil), 'Started')
  assert.equal(formatPointValue({ ...coil, value: false }), 'Stopped')
  assert.equal(formatPointValue({ ...coil, point: 'load_pump', value: false }), 'Stopped')
  for (const label of ['Open', 'Closed', 'On', 'Off']) {
    assert.notEqual(formatPointValue(coil), label)
  }
})

test('an unreadable point never shows a value, a zero or a stale number', () => {
  const expired = point({ unreadable: true, unreadable_reason: 'expired', value: null, display_value: null, expires_in_s: 0 })
  assert.equal(pointStatus(expired), 'unreadable')
  // The mocker's reason is carried through: "expired" on a replayed point means
  // the scheduler stalled, which is a different problem from "never set".
  assert.equal(formatPointValue(expired), 'Unreadable · expired')
  assert.equal(formatExpiry(expired), 'expired')
  const never = point({ unreadable: true, unreadable_reason: 'never set', value: null, display_value: null, expires_in_s: null })
  assert.equal(formatPointValue(never), 'Unreadable · never set')
  // Even if a value leaks through alongside unreadable, the verdict wins.
  const contradictory = point({ unreadable: true, unreadable_reason: 'expired', value: 95.2, display_value: 95.2 })
  assert.equal(formatPointValue(contradictory), 'Unreadable · expired')
  assert.ok(!formatPointValue(contradictory).includes('95.2'))
})

test('zero and false are readings, not absences', () => {
  assert.equal(formatPointValue(point({ value: 0, display_value: 0 })), '0 °F')
  const binary = point({
    key: 'cm.1.cc_mode', point: 'cc_mode', class: 'command', type: 'binary',
    unit: 'active = LWT, inactive = EWT', replayable: false, actuator: 'cm.binary.cc_mode',
    value: false, display_value: false, expires_in_s: null,
  })
  assert.equal(formatPointValue(binary), 'Entering water (EWT)')
  assert.equal(formatPointValue({ ...binary, value: true, display_value: true }), 'Leaving water (LWT)')
})

test('a dark point says so whether or not the mocker answered', () => {
  // Structural: it has no recording column, so it stays dark even on a healthy
  // mocker, and must keep saying so when the mocker is unreachable.
  const dark = point({
    key: 'cm.1.alarm_state', point: 'alarm_state', type: 'binary', unit: null,
    csv_column: null, replayable: false, live: true, unreadable: true,
    unreadable_reason: 'never set', value: null, display_value: null, expires_in_s: null,
  })
  assert.equal(pointStatus(dark), 'dark')
  assert.equal(formatPointValue(dark), STATUS_LABELS.dark)
  assert.equal(formatExpiry(dark), 'never set')
  assert.equal(pointStatus({ ...dark, live: false }), 'dark')
})

test('a point the mocker did not report is unknown, not readable', () => {
  const absent = point({ live: false, unreadable: null, value: null, display_value: null })
  assert.equal(pointStatus(absent), 'unknown')
  assert.equal(formatPointValue(absent), STATUS_LABELS.unknown)
  assert.equal(formatExpiry(absent), '—')
  assert.equal(formatWriter(absent), '—')
})

test('validity and writer come from the mocker, not from our own record', () => {
  assert.equal(formatExpiry(point()), '7.1 s left')
  assert.equal(formatWriter(point()), 'emulator · 1.9 s ago')
  assert.equal(formatObservedWrite(point()), null)
  assert.equal(formatObservedWrite(point({ observed_write: { seq: 7, value: true } })), 'seq 7 · true')
})

test('measured points split into the two that are replayed and the rest', () => {
  const device = {
    measured: [
      point(),
      point({ key: 'cm.1.lwt_source', point: 'lwt_source' }),
      point({ key: 'cm.1.alarm_state', point: 'alarm_state', replayable: false, csv_column: null }),
      point({ key: 'cm.1.hp_fault_counter', point: 'hp_fault_counter', replayable: false, csv_column: null }),
    ],
  }
  const { replayed, dark } = splitMeasured(device)
  assert.deepEqual(replayed.map((item) => item.point), ['lwt_load', 'lwt_source'])
  assert.deepEqual(dark.map((item) => item.point), ['alarm_state', 'hp_fault_counter'])
})

test('only commands with an actuator are offered as step evidence', () => {
  const device = {
    commands: [
      point({ key: 'cm.1.mc_switch', point: 'mc_switch', class: 'command', actuator: 'cm.mode' }),
      point({ key: 'cm.1.test_mode', point: 'test_mode', class: 'command', actuator: null }),
      point({ key: 'cm.1.fault_count_reset', point: 'fault_count_reset', class: 'command', actuator: null }),
    ],
  }
  assert.deepEqual(actuatorCommands(device).map((item) => item.actuator), ['cm.mode'])
  assert.deepEqual(nonActuatorCommands(device).map((item) => item.point), ['test_mode', 'fault_count_reset'])
})

test('connection states are distinguishable and never claim health they lack', () => {
  const base = {
    url: 'http://127.0.0.1:8090', contract: 1, contract_expected: 1, contract_ok: true,
    boot_id: 'a1b2c3d4', served_families: ['arctic', 'climate_master', 'cm_circulation'],
    climate_master_served: true, circulation_served: true, reachable: true, error: null,
    run: { run_id: 'run-42' },
  }
  assert.equal(connectionSummary(base).state, 'ok')

  const down = connectionSummary({ ...base, reachable: false, error: 'mocker unreachable at http://127.0.0.1:8090' })
  assert.equal(down.state, 'down')
  assert.match(down.detail, /unreachable/)

  const mismatch = connectionSummary({ ...base, contract: 2, contract_ok: false })
  assert.equal(mismatch.state, 'warn')
  assert.match(mismatch.label, /mocker speaks 2/)

  const notServed = connectionSummary({
    ...base, climate_master_served: false, circulation_served: false,
    error: 'Neither climate_master nor cm_circulation is in MOCKER_FAMILIES (arctic)',
  })
  assert.equal(notServed.state, 'down')
  assert.match(notServed.label, /not assigned to the mocker/)

  // A reachable mocker that is missing a family is a warning, not health.
  const partial = connectionSummary({ ...base, served_families: ['arctic'], error: 'mocker does not serve climate_master' })
  assert.equal(partial.state, 'warn')

  assert.equal(connectionSummary(null).state, 'down')
})
