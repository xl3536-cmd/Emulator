import test from 'node:test'
import assert from 'node:assert/strict'
import { deviceName, renameDevice, bindingDeviceName } from './deviceNames.js'
import { buildDeviceOverview, mockedHeatPumpDevices } from '../dashboard/deviceOverview.js'

const config = () => ({
  rtd: { sensors: [{ sensor_name: 'T1', name: '', board_index: 0 }] },
  grundfos: { devices: [{ pump: { id: 37, name: 'Old pump', device_id: 100011, mac: 11 }, recording_prefix: 'Boiler_Loop' }] },
  valves: { ball_valves: [{ id: 'CV1', name: 'Old valve', profile_type: 'cv' }] },
  leak_sensors: { sensors: [{ id: 'LS1', name: 'Old leak' }] },
  arctic_hp: { devices: [{ device_id: 1, name: 'Old Arctic', unit_id: 4 }] },
  climate_master: { devices: [{ heat_pump: { id: 1, name: 'Old heat pump', mac: 34 } }] },
})

for (const [family, id] of [['rtd', 'T1'], ['pump', 37], ['valve', 'CV1'], ['leak', 'LS1'], ['arctic', 1], ['climate_master', 1], ['cm_circulation', 1]]) {
  test(`${family}: renaming preserves device identity and other configuration`, () => {
    const before = config()
    const saved = renameDevice(before, family, id, '  Any name / East loop  ')
    assert.equal(deviceName(saved, family, id), 'Any name / East loop')
    assert.deepEqual(before, config())
    assert.equal(saved.rtd.sensors[0].sensor_name, 'T1')
    assert.equal(saved.grundfos.devices[0].pump.id, 37)
    assert.equal(saved.grundfos.devices[0].recording_prefix, 'Boiler_Loop')
    assert.equal(saved.arctic_hp.devices[0].unit_id, 4)
    assert.equal(saved.climate_master.devices[0].heat_pump.mac, 34)
  })
}

test('mocked cards resolve the same configured names as their wired cards', () => {
  let saved = renameDevice(config(), 'arctic', 1, 'West roof unit')
  saved = renameDevice(saved, 'climate_master', 1, 'Basement heat pump')
  saved = renameDevice(saved, 'cm_circulation', 1, 'Basement circulation')
  const schedule = { report: { bindings: [] }, settings: { mocker_families: ['arctic', 'climate_master', 'cm_circulation'] } }
  const cards = mockedHeatPumpDevices(schedule, saved)
  assert.equal(cards.find((d) => d.key === 'mocker:arctic:1').title, 'West roof unit')
  assert.equal(cards.find((d) => d.key === 'mocker:cm:1').title, 'Basement heat pump')
  assert.equal(cards.find((d) => d.key === 'mocker:cm_circulation:1').title, 'Basement circulation')
  assert.equal(buildDeviceOverview(saved, {}).find((d) => d.key === 'arctic:1').title, 'West roof unit')
})

test('RTD display names leave recorded-temperature lookup intact', () => {
  const saved = renameDevice(config(), 'rtd', 'T1', 'Tank return')
  const schedule = { owns_outputs: true, report: { bindings: [{ family: 'rtd', device: 'T1' }] }, output_values: { rtd: { T1: 42 } } }
  const [card] = buildDeviceOverview(saved, { scheduling: schedule })
  assert.equal(card.title, 'Tank return')
  assert.equal(card.key, 'rtd:T1')
  assert.equal(card.metrics.find((m) => m.label === 'Recorded target').value, 42)
  assert.equal(bindingDeviceName(saved, { family: 'rtd', device: 'T1' }), 'Tank return')
})

test('binding labels and live overview follow saved names without changing IDs', () => {
  const saved = renameDevice(config(), 'pump', 37, 'Chilled water booster')
  assert.equal(bindingDeviceName(saved, { family: 'pump', device: 37 }), 'Chilled water booster')
  assert.equal(bindingDeviceName(saved, { family: 'mocker', device: 'arctic', field: 'arctic.1.outlet_water_temp' }), 'Old Arctic')
  assert.equal(buildDeviceOverview(saved, {}).find((d) => d.key === 'pump:37').title, 'Chilled water booster')
})

test('virtual names survive serialization and duplicate labels do not merge devices', () => {
  let saved = renameDevice({}, 'climate_master', 1, 'Same label')
  saved = renameDevice(saved, 'climate_master', 2, 'Same label')
  saved = JSON.parse(JSON.stringify(saved))
  const cards = mockedHeatPumpDevices({ report: {}, settings: { mocker_families: ['climate_master'] } }, saved)
  assert.deepEqual(cards.map((d) => d.title), ['Same label', 'Same label'])
  assert.notEqual(cards[0].key, cards[1].key)
  assert.throws(() => renameDevice(saved, 'climate_master', 1, '   '), /card name/)
  assert.throws(() => renameDevice(saved, 'pump', 99, 'Missing'), /no longer configured/)
})
