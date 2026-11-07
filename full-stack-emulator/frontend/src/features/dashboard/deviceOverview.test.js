import test from 'node:test'
import assert from 'node:assert/strict'
import { buildDeviceOverview, formatValue, mockedHeatPumpDevices } from './deviceOverview.js'

test('missing readings stay unavailable while zero and false remain valid', () => {
  assert.equal(formatValue(null), '—')
  assert.equal(formatValue(undefined), '—')
  assert.equal(formatValue(NaN), '—')
  assert.equal(formatValue(Infinity), '—')
  assert.equal(formatValue(0, 'V'), '0 V')
  assert.equal(formatValue(false), 'Off')
  const [device] = buildDeviceOverview({ rtd: { sensors: [{ sensor_name: 'T1', board_index: 0, position: 1, bit_width: 5 }] } })
  assert.equal(device.status, 'Awaiting snapshot')
  assert.equal(formatValue(device.metrics[0].value), '—')
})

test('excluded RTDs keep their own source and are not shown as scheduled', () => {
  const config = { rtd: { sensors: [{ sensor_name: 'T1' }, { sensor_name: 'T2' }] } }
  const runtime = { rtd: { hardware_available: true, sensors: [{ sensor_name: 'T1', estimated_temperature_c: 0, output_source: 'schedule' }, { sensor_name: 'T2', estimated_temperature_c: 20, output_source: 'override' }] }, scheduling: {
    owns_outputs: true, report: { bindings: [{ family: 'rtd', device: 'T1' }] }, output_values: { rtd: { T1: 0 } },
  } }
  const [t1, t2] = buildDeviceOverview(config, runtime)
  assert.equal(t1.metrics.find((m) => m.label === 'Recorded target').value, 0)
  assert.equal(t2.status, 'Excluded from replay')
  assert.equal(t2.source, 'Saved temperature override')
  assert.equal(t2.metrics.some((m) => m.label === 'Recorded target'), false)
})

test('pump native units, zero fault codes, enum states and stale telemetry are preserved', () => {
  const config = { grundfos: { devices: [{ pump: { id: 1, name: 'SP0' } }] } }
  const runtime = { grundfos: { devices: [{ id: 1, running: true, live: false, values: { 'analogInput,5': 0, 'analogInput,0': 0, 'multiStateInput,1': 2 } }], points: [
    { object: 'analogInput,5', name: 'Flow', unit: 'm³/h' }, { object: 'analogInput,0', name: 'FaultCodes' },
    { object: 'multiStateInput,1', name: 'ActualOperatingMode', choices: { 2: 'Stop' } },
  ] } }
  const [pump] = buildDeviceOverview(config, runtime)
  assert.equal(pump.status, 'Telemetry stale')
  assert.equal(pump.metrics[0].value, 0)
  assert.equal(pump.metrics[0].unit, 'm³/h')
  assert.equal(pump.extra[0].value, 0)
  assert.equal(pump.metrics[1].value, 'Stop')
})

const schedule = () => ({ owns_outputs: true, applied_row: 0, output_age_s: 2, mocker_valid_for_s: 5,
  settings: { mocker_families: ['arctic', 'climate_master', 'cm_circulation'] },
  report: { bindings: [{ family: 'mocker', field: 'arctic.1.outlet_water_temp' }] },
  output_values: { mocker: { 'arctic.1.outlet_water_temp': 0 } },
  mocker_commands: { 'arctic.1.unit_onoff': { value: false, seq: 0 }, 'cm_circulation.1.load_pump': { value: 0, seq: 1 } },
})

test('mocked Arctic replaces the wired path during replay and mocker TTL expiry is explicit', () => {
  const config = { arctic_hp: { devices: [{ device_id: 1, unit_id: 1, name: 'Arctic 1' }] } }
  const run = schedule()
  const devices = buildDeviceOverview(config, { scheduling: run })
  assert.equal(devices.some((d) => d.key === 'arctic:1'), false)
  const arctic = devices.find((d) => d.key === 'mocker:arctic:1')
  assert.equal(arctic.metrics.find((m) => m.label === 'Outlet water').value, 0)
  assert.equal(arctic.extra[0].value, 'Off')
  assert.equal(arctic.status, 'Last push accepted')
  run.output_age_s = 5
  assert.equal(mockedHeatPumpDevices(run)[0].status, 'Push expired')
  run.output_failed = true
  assert.equal(mockedHeatPumpDevices(run)[0].status, 'Output error')
  assert.equal(buildDeviceOverview(config, { scheduling: { state: 'IDLE' } }).some((d) => d.key === 'arctic:1'), true)
})

test('circulation relays show observed open/closed commands without inventing a measurement', () => {
  const devices = mockedHeatPumpDevices(schedule())
  const relay = devices.find((d) => d.key === 'mocker:cm_circulation:1')
  assert.equal(relay.metrics[0].value, 'Open (0)')
  assert.equal(relay.metrics[1].value, undefined)
  assert.equal(relay.status, 'Writes observed')
  assert.equal(devices.find((d) => d.key === 'mocker:cm_circulation:2').status, 'Awaiting controller writes')
})

test('missing valve hardware does not become a false detector signal', () => {
  const config = { valves: { ball_valves: [{ id: 'OV1', name: 'OV', profile_type: 'ov', enabled: true }] } }
  const [device] = buildDeviceOverview(config, { valves: { ball_valves: [{ id: 'OV1', missing_board: true, detector_open_active: false }] } })
  assert.equal(device.status, 'Hardware unavailable')
  assert.equal(device.metrics.find((m) => m.label === 'Open detector').value, null)
})
