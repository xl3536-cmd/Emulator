import { deviceName } from '../config/deviceNames.js'

export const FAMILIES = [
  ['rtd', 'RTD'], ['pump', 'Grundfos'], ['valve', 'Valves'],
  ['heat-pump', 'Heat pumps'], ['leak', 'Leak sensors'],
]

const HEAT_PUMPS = [
  { family: 'arctic', prefix: 'arctic', name: 'Arctic', unit: '°C',
    readings: [['water_tank_temp', 'Water tank'], ['outlet_water_temp', 'Outlet water'], ['inlet_water_temp', 'Inlet water'], ['outdoor_ambient_temp', 'Outdoor ambient']],
    commands: [['unit_onoff', 'Power'], ['working_mode', 'Working mode'], ['cooling_setpoint', 'Cooling setpoint'], ['hot_water_setpoint', 'Hot water setpoint'], ['esp32_mode', 'Temperature source']] },
  { family: 'climate_master', prefix: 'cm', name: 'ClimateMaster', unit: '°F',
    readings: [['lwt_source', 'Source leaving water'], ['lwt_load', 'Load leaving water']],
    commands: [['emergency_shutdown', 'Emergency shutdown'], ['mc_switch', 'Cooling mode'], ['cl_setpoint_command', 'Cooling setpoint'], ['ht_setpoint_command', 'Heating setpoint']] },
]

export function formatValue(value, unit = '') {
  if (value == null || value === '' || (typeof value === 'number' && !Number.isFinite(value))) return '—'
  if (typeof value === 'boolean') return value ? 'On' : 'Off'
  return `${typeof value === 'number' ? value.toLocaleString(undefined, { maximumFractionDigits: 2 }) : value}${unit ? ` ${unit}` : ''}`
}

const metric = (label, value, unit = '') => ({ label, value, unit })
const by = (items, field) => new Map((items || []).map((item) => [String(item[field]), item]))
const bound = (schedule, family, id) => (schedule.report?.bindings || []).some((b) => b.family === family && String(b.device) === String(id))
const titleCase = (text) => String(text || '').replaceAll('_', ' ').replace(/([a-z])([A-Z])/g, '$1 $2')
function commandReading(device, point, value) {
  if (value == null) return { value, unit: '' }
  const choices = point === 'working_mode' ? { 0: 'Cooling', 1: 'Floor heating', 2: 'Fan coil heating', 5: 'Hot water' } :
    point === 'unit_onoff' ? { 0: 'Off', 1: 'On' } : point === 'mc_switch' ? { 0: 'Heating', 1: 'Cooling' } :
      ['cc_mode', 'hc_mode'].includes(point) ? { 0: 'Entering water', 1: 'Leaving water' } : null
  const unit = /setpoint|^(cld|htd)$/.test(point) ? device.unit : ''
  return { value: choices?.[Number(value)] ?? value, unit }
}

export function mockedHeatPumpDevices(schedule = {}, config = {}) {
  if (!schedule.report) return []
  const enabled = schedule.settings?.mocker_families || []
  const values = schedule.output_values?.mocker || {}
  const commands = schedule.mocker_commands || {}
  const applied = schedule.applied_row >= 0
  const expired = schedule.output_age_s != null && schedule.mocker_valid_for_s != null && schedule.output_age_s >= schedule.mocker_valid_for_s
  const devices = HEAT_PUMPS.filter((d) => enabled.includes(d.family)).flatMap((device) => [1, 2].map((id) => {
    const key = (point) => `${device.prefix}.${id}.${point}`
    const hasBinding = (schedule.report.bindings || []).some((b) => b.family === 'mocker' && String(b.field).startsWith(`${device.prefix}.${id}.`))
    const status = schedule.output_failed ? 'Output error' : !hasBinding ? 'No recorded measurements' : !applied ? 'Awaiting data' : expired ? 'Push expired' : 'Last push accepted'
    return {
      key: `mocker:${device.prefix}:${id}`, family: 'heat-pump', mockerFamily: device.family,
      title: deviceName(config, device.family, id), source: 'Scheduled measurements · mocker', status,
      attention: Boolean(schedule.output_failed || expired || !hasBinding),
      detail: 'Last successful emulator push; these values are not a fresh read from the mocker. Commands below come from observed controller writes.',
      metrics: device.readings.map(([point, label]) => metric(label, values[key(point)], device.unit)),
      extra: [...device.commands, ...Object.keys(commands)
        .filter((name) => name.startsWith(`${device.prefix}.${id}.`) && !device.commands.some(([point]) => key(point) === name))
        .map((name) => [name.split('.').slice(2).join('.'), titleCase(name.split('.').slice(2).join('.'))])].flatMap(([point, label]) => {
        const reading = commandReading(device, point, commands[key(point)]?.value)
        return [metric(label, reading.value, reading.unit),
        ...(commands[key(point)] ? [metric(`${label} write sequence`, commands[key(point)].seq)] : []),
      ] }),
    }
  }))
  if (enabled.includes('cm_circulation')) {
    devices.push(...[1, 2].map((id) => {
      const keys = ['load_pump', 'source_pump'].map((point) => `cm_circulation.${id}.${point}`)
      return {
        key: `mocker:cm_circulation:${id}`, family: 'heat-pump', mockerFamily: 'cm_circulation',
        title: deviceName(config, 'cm_circulation', id), source: 'Observed controller writes · mocker',
        status: keys.some((key) => commands[key]) ? 'Writes observed' : 'Awaiting controller writes', attention: false,
        detail: 'Command states only, not physical pump feedback. 0 = relay open; 1 = relay closed. No measurement replay is assigned to these relays.',
        metrics: keys.map((key, i) => {
          const value = commands[key]?.value
          return metric(i === 0 ? 'Load pump relay' : 'Source pump relay', value === 0 || value === false ? 'Open (0)' : value === 1 || value === true ? 'Closed (1)' : value)
        }),
        extra: keys.map((key, i) => metric(`${i === 0 ? 'Load' : 'Source'} write sequence`, commands[key]?.seq)),
      }
    }))
  }
  return devices
}

export function buildDeviceOverview(config = {}, runtime = {}) {
  const schedule = runtime.scheduling || {}
  const owns = schedule.owns_outputs ?? (schedule.row_count > 0 && schedule.state !== 'IDLE')
  const devices = []
  const rtd = runtime.rtd || {}
  const readings = by(rtd.sensors, 'sensor_name')
  for (const sensor of config.rtd?.sensors || []) {
    const reading = readings.get(sensor.sensor_name)
    const scheduled = owns && bound(schedule, 'rtd', sensor.sensor_name)
    const excluded = owns && Boolean(schedule.report) && !scheduled
    devices.push({
      key: `rtd:${sensor.sensor_name}`, family: 'rtd', title: deviceName(config, 'rtd', sensor.sensor_name),
      source: scheduled ? 'Scheduled temperature' : reading?.output_source === 'override' ? 'Saved temperature override' : 'Manual board bits',
      status: !reading ? 'Awaiting snapshot' : !rtd.hardware_available || rtd.hardware_error ? 'Hardware offline' : excluded ? 'Excluded from replay' : 'Output available',
      attention: !reading || !rtd.hardware_available || Boolean(rtd.hardware_error),
      detail: rtd.hardware_error || `Board ${sensor.board_index} · chain position ${sensor.position} · ${sensor.bit_width}-bit. Temperature is an estimate from the ladder code.${excluded ? ' Excluded from replay; prior output retained.' : ''}`,
      metrics: [metric('Board estimate', reading?.estimated_temperature_c, '°C'), metric('Resistance', reading?.resistance_ohms, 'Ω'),
        ...(scheduled ? [metric('Recorded target', schedule.output_values?.rtd?.[sensor.sensor_name], '°C')] : [])],
      extra: [metric('Ladder code', reading?.code), metric('Transmitted byte', reading?.wire_code)],
    })
  }

  const pumps = by(runtime.grundfos?.devices, 'id')
  const points = runtime.grundfos?.points || []
  const primaryPoints = new Set(['analogInput,5', 'analogInput,4', 'analogInput,13', 'analogInput,22', 'multiStateInput,0', 'multiStateInput,1', 'analogInput,9', 'binaryInput,0'])
  for (const configDevice of config.grundfos?.devices || []) {
    const pump = pumps.get(String(configDevice.pump.id))
    const pointMetric = (point) => {
      const value = pump?.values?.[point.object]
      return metric(titleCase(point.name), value == null ? null : point.choices?.[value] ?? value, point.choices ? '' : point.unit)
    }
    devices.push({
      key: `pump:${configDevice.pump.id}`, family: 'pump', title: configDevice.pump.name,
      source: owns && bound(schedule, 'pump', configDevice.pump.id) ? 'Scheduled measurements · controller commands' : 'Pump engine',
      status: pump?.error ? 'Transport error' : pump?.live ? 'Engine live' : pump?.running ? 'Telemetry stale' : 'Stopped',
      attention: !pump?.live,
      detail: pump?.error || `${configDevice.serial_port || 'Adapter not assigned'} · MAC ${configDevice.pump.mac} · device ${configDevice.pump.device_id}. Values are served by the emulator.`,
      metrics: points.filter((p) => primaryPoints.has(p.object)).map(pointMetric),
      extra: points.filter((p) => !primaryPoints.has(p.object)).map(pointMetric),
    })
  }

  const valves = by(runtime.valves?.ball_valves, 'id')
  for (const item of config.valves?.ball_valves || []) {
    const valve = valves.get(String(item.id))
    const offline = !valve || valve.missing_board || Boolean(valve.error)
    const signal = (key) => offline ? null : valve[key]
    devices.push({
      key: `valve:${item.id}`, family: 'valve', title: `${item.name} · ${item.id}`,
      source: valve?.mode === 'STARTUP_PRESET' ? 'Initial mode preset held until controller start' : valve?.override_active ? 'Manual VIN override' : 'Controller inputs · valve emulator feedback',
      status: !item.enabled ? 'Disabled' : offline ? 'Hardware unavailable' : titleCase(valve.mode),
      attention: item.enabled && offline,
      detail: valve?.error || `${item.profile_type.toUpperCase()} valve. Scheduling observes dispatch; it does not replay recorded valve commands.`,
      metrics: item.profile_type === 'cv' ? [metric('Command VIN', signal('vin'), 'V'), metric('Feedback VOUT', signal('vout'), 'V'), metric('Detector', signal('detector_active'))] :
        [metric('Position', signal('position')), metric('Pending action', signal('pending_action') || (offline ? null : 'None')), metric('Open detector', signal('detector_open_active')), metric('Close detector', signal('detector_close_active'))],
      extra: item.profile_type === 'cv' ? [metric('Target VOUT', signal('target_vout'), 'V')] : [metric('Open feedback output', signal('open_feedback_output_on')), metric('Close feedback output', signal('close_feedback_output_on'))],
    })
  }

  const mockDevices = mockedHeatPumpDevices(schedule, config)
  devices.push(...mockDevices)
  const mockArctic = owns && schedule.settings?.mocker_families?.includes('arctic')
  if (!mockArctic) {
    const arctics = by(runtime.arctic_hp?.devices, 'device_id')
    const server = runtime.arctic_hp?.server || {}
    for (const item of config.arctic_hp?.devices || []) {
      const device = arctics.get(String(item.device_id))
      const registers = device?.registers || []
      const registerMetric = (register) => metric(register.name, register.value, register.unit)
      const primary = registers.filter((r) => r.access === 'writable' || /water|ambient/i.test(r.name))
      const primaryAddresses = new Set(primary.map((r) => r.address))
      devices.push({
        key: `arctic:${item.device_id}`, family: 'heat-pump', title: item.name,
        source: owns && bound(schedule, 'arctic', item.device_id) ? 'Scheduled measurements · wired RTU' : 'Wired Arctic RTU emulator',
        status: !device ? 'Awaiting snapshot' : server.running && server.transport_available ? 'Server running' : 'Server offline',
        attention: !device || !server.running || !server.transport_available,
        detail: `${server.port || 'Serial port not assigned'} · unit ${item.unit_id}. Local register state; commands reflect controller writes.${server.message ? ` ${server.message}` : ''}`,
        metrics: primary.map(registerMetric), extra: registers.filter((r) => !primaryAddresses.has(r.address)).map(registerMetric),
      })
    }
  }

  const leaks = by(runtime.leak_sensors?.sensors, 'id')
  for (const item of config.leak_sensors?.sensors || []) {
    const leak = leaks.get(String(item.id))
    devices.push({
      key: `leak:${item.id}`, family: 'leak', title: item.name, source: 'Standalone output',
      status: leak?.available ? 'Output available' : 'Hardware offline', attention: !leak?.available,
      detail: leak?.error || `Stack ${item.stack ?? item.output_channel?.stack ?? leak?.stack ?? '—'} · channel ${item.channel ?? item.output_channel?.channel ?? leak?.channel ?? '—'}. Excluded from synchronized replay.`,
      metrics: [metric('Output setting', leak?.voltage, 'V')], extra: [],
    })
  }
  return devices
}
